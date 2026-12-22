
import hashlib
import hmac
import json
import os
import time
import uuid
from urllib.parse import urlencode

import httpx


# Application signing key extracted from Progress Plus APK
APP_HMAC_SECRET = "pUzHUW2WX54uCzhO8JC2eQ6g1Ol21upw"

WEBETU_BASE = "https://api-webetu.mesrs.dz"
WEBETU_INFOS = f"{WEBETU_BASE}/api/infos"
DEFAULT_ONOU_BASE = "https://gs-api.onou.dz/api"


class OnouError(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class ProgressOnouClient:

    WILAYA_ID = "11"

    def __init__(self):
        self.username = os.environ["ONOU_REGISTRATION_NUMBER"].strip()
        self.password = os.environ["ONOU_PASSWORD"]

        self.onou_base = DEFAULT_ONOU_BASE
        self.uuid = None
        self.progress_token = None
        self.onou_token = None
        self.profile = {}

        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/plain, */*",
                "User-Agent": "okhttp/4.12.0",
            },
        )

    def _headers(self, body_text="", auth=None):
        ts = str(int(time.time()))
        nonce = str(uuid.uuid4())

        message = f"{ts}|{nonce}|{body_text}".encode()

        signature = hmac.new(
            APP_HMAC_SECRET.encode(),
            message,
            hashlib.sha256
        ).hexdigest()

        headers = {
            "X-Timestamp": ts,
            "X-Nonce": nonce,
            "X-Signature": signature,
        }

        if auth:
            headers["authorization"] = auth

        return headers

    async def request(
        self,
        method,
        url,
        *,
        params=None,
        payload=None,
        auth=None
    ):
        if params:
            url += (
                "&" if "?" in url else "?"
            ) + urlencode({
                k: str(v)
                for k, v in params.items()
                if v is not None
            })

        body = (
            json.dumps(
                payload,
                ensure_ascii=False,
                separators=(",", ":")
            )
            if payload is not None
            else ""
        )

        try:
            response = await self.client.request(
                method,
                url,
                content=body.encode() if payload is not None else None,
                headers=self._headers(body, auth),
            )

        except httpx.HTTPError as exc:
            raise OnouError(
                f"فشل الاتصال بالخادم: "
                f"{method} {url} | "
                f"{type(exc).__name__}: {str(exc)[:200]}"
            ) from exc

        try:
            data = response.json()
        except Exception:
            data = response.text

        if not response.is_success:

            msg = (
                data.get("message") or data.get("error")
                if isinstance(data, dict)
                else str(data or "")
            )

            if response.status_code in (401, 403):
                msg = (
                    "رفض الخادم المصادقة؛ "
                    "تحقق من بيانات الدخول أو صلاحية الجلسة"
                )

            raise OnouError(
                str(msg or f"خطأ HTTP {response.status_code}")[:350],
                response.status_code
            )

        return data

    @staticmethod
    def _list(data):

        if isinstance(data, list):
            return data

        if isinstance(data, dict):
            for key in ("data", "items", "results"):
                value = data.get(key)

                if isinstance(value, list):
                    return value

        return []

    async def login_progress(self):

        config = await self.request(
            "GET",
            f"{WEBETU_INFOS}/configuration"
        )

        if isinstance(config, dict) and config.get("urlApiOnou"):

            candidate = str(config["urlApiOnou"]).rstrip("/")

            if (
                candidate.startswith("https://")
                and (
                    candidate.endswith(".onou.dz")
                    or ".onou.dz/" in candidate
                )
            ):
                self.onou_base = (
                    candidate
                    if candidate.endswith("/api")
                    else candidate + "/api"
                )

        data = await self.request(
            "POST",
            f"{WEBETU_BASE}/api/authentication/v1/",
            payload={
                "username": self.username,
                "password": self.password,
            }
        )

        if (
            not isinstance(data, dict)
            or not data.get("token")
            or not data.get("uuid")
        ):
            raise OnouError(
                "لم يُرجع تسجيل الدخول رمز Progress ومعرّف UUID؛ "
                "تحقق من بيانات الدخول أو بنية رد الخادم"
            )

        self.progress_token = str(data["token"])
        self.uuid = str(data["uuid"])

    async def load_profile(self):

        import asyncio

        year = await self.request(
            "GET",
            f"{WEBETU_INFOS}/AnneeAcademiqueEncours",
            auth=self.progress_token
        )

        year_id = year.get("id") if isinstance(year, dict) else None

        if not year_id:
            raise OnouError(
                "تعذّر تحديد السنة الجامعية الحالية"
            )

        uid = self.uuid

        individual, dia_single, dia_list, housing_list = (
            await asyncio.gather(
                self.request(
                    "GET",
                    f"{WEBETU_INFOS}/bac/{uid}/individu",
                    auth=self.progress_token
                ),
                self.request(
                    "GET",
                    f"{WEBETU_INFOS}/bac/{uid}/anneeAcademique/{year_id}/dia",
                    auth=self.progress_token
                ),
                self.request(
                    "GET",
                    f"{WEBETU_INFOS}/bac/{uid}/dias",
                    auth=self.progress_token
                ),
                self.request(
                    "GET",
                    f"{WEBETU_INFOS}/bac/{uid}/demandesHebregement",
                    auth=self.progress_token
                ),
            )
        )

        dia_items = self._list(dia_list)

        latest = (
            sorted(
                dia_items,
                key=lambda x: int(x.get("id") or 0)
            )[-1]
            if dia_items
            else {}
        )

        if isinstance(dia_single, list):
            dia_single = dia_single[0] if dia_single else {}

        dia = {
            **(latest or {}),
            **(dia_single or {})
        }

        if not dia:
            raise OnouError(
                "لم يُرجع حسابك بيانات التسجيل الجامعي"
            )

        dia_id = dia.get("id")

        wilaya_resp = (
            await self.request(
                "GET",
                f"{WEBETU_INFOS}/wilayaInscription/{dia_id}",
                auth=self.progress_token
            )
            if dia_id
            else None
        )

        if isinstance(wilaya_resp, dict):
            wilaya = wilaya_resp.get(
                "id",
                wilaya_resp.get(
                    "wilayaId",
                    wilaya_resp.get(
                        "refCodeWilaya",
                        wilaya_resp.get("code")
                    )
                )
            )
        else:
            wilaya = wilaya_resp

        housing = self._list(housing_list)

        selected_housing = next(
            (
                x for x in housing
                if x.get("idAnneeAcademique") == year_id
            ),
            None
        )

        if selected_housing is None:
            selected_housing = next(
                (
                    x for x in reversed(housing)
                    if x.get("idResidance") is not None
                ),
                None
            )

        if wilaya is None:
            wilaya = dia.get(
                "wilayaId",
                dia.get("refCodeWilaya")
            )

            if wilaya is None and selected_housing:
                wilaya = selected_housing.get(
                    "idWilaya",
                    selected_housing.get("wilayaId")
                )

        self.profile = {
            "individual": (
                individual
                if isinstance(individual, dict)
                else {}
            ),
            "dia": dia,
            "year": year,
            "wilaya_from_profile": wilaya,
            "residence": (
                selected_housing.get("idResidance")
                if selected_housing
                else None
            ),
        }

    async def login_onou(self, force=False):

        if self.onou_token and not force:
            return self.onou_token

        payload = {
            "uuid": self.uuid,
            "wilaya": self.WILAYA_ID,
            "residence": self.profile["residence"],
            "token": self.progress_token,
        }

        data = await self.request(
            "POST",
            f"{self.onou_base}/loginpwebetu",
            payload=payload
        )

        token = (
            data.get("token")
            if isinstance(data, dict)
            else None
        )

        if (
            not token
            and isinstance(data, dict)
            and isinstance(data.get("data"), dict)
        ):
            token = data["data"].get("token")

        if not token:
            raise OnouError(
                "رفضت خدمة ONOU إنشاء جلسة الإطعام"
            )

        self.onou_token = str(token)

        return self.onou_token

    def _onou_params(self):

        return {
            "uuid": self.uuid,
            "token": self.progress_token,
            "wilaya": self.WILAYA_ID,
            "residence": self.profile["residence"],
        }

    async def _onou_get(self, path):

        await self.login_onou()

        try:
            return await self.request(
                "GET",
                f"{self.onou_base}{path}",
                params=self._onou_params(),
                auth=f"Bearer {self.onou_token}"
            )

        except OnouError as exc:

            if exc.status not in (401, 403):
                raise

            await self.login_onou(force=True)

            return await self.request(
                "GET",
                f"{self.onou_base}{path}",
                params=self._onou_params(),
                auth=f"Bearer {self.onou_token}"
            )

    async def depots(self):

        data = await self._onou_get("/getdepotres")

        if isinstance(data, dict):

            for key in ("depots", "restaurants"):
                if isinstance(data.get(key), list):
                    return data[key]

            if isinstance(data.get("data"), dict):

                for key in ("depots", "restaurants"):
                    if isinstance(data["data"].get(key), list):
                        return data["data"][key]

        return self._list(data)

    async def reservations(self):

        data = await self._onou_get(
            "/meal-reservations/student"
        )

        if (
            isinstance(data, dict)
            and isinstance(data.get("reservations"), list)
        ):
            return data["reservations"]

        if (
            isinstance(data, dict)
            and isinstance(data.get("data"), dict)
            and isinstance(data["data"].get("reservations"), list)
        ):
            return data["data"]["reservations"]

        return self._list(data)

    @staticmethod
    def reservation_meal_id(item):

        try:
            direct = int(
                item.get(
                    "menu_type",
                    item.get(
                        "mealId",
                        item.get("type_repas", 0)
                    )
                )
            )
        except (TypeError, ValueError):
            direct = 0

        if direct in (1, 2, 3):
            return direct

        label = " ".join(
            str(item.get(k, ""))
            for k in (
                "mealtype_fr",
                "mealtype_ar",
                "mealLabel"
            )
        ).lower()

        if "petit" in label or "فطور" in label:
            return 1

        if (
            "déjeuner" in label
            or "dejeuner" in label
            or "غداء" in label
        ):
            return 2

        if (
            "dîner" in label
            or "diner" in label
            or "عشاء" in label
        ):
            return 3

        return 0

    async def reserve_batch(
        self,
        dates,
        meal_type,
        depot_id
    ):

        await self.login_onou()

        details = [
            json.dumps(
                {
                    "date_reserve": d,
                    "menu_type": int(meal_type),
                    "idDepot": int(depot_id)
                },
                ensure_ascii=False,
                separators=(",", ":")
            )
            for d in dates
        ]

        payload = {
            "uuid": self.uuid,
            "wilaya": self.WILAYA_ID,
            "residence": self.profile["residence"],
            "token": self.progress_token,
            "details": details,
        }

        try:
            return await self.request(
                "POST",
                f"{self.onou_base}/reservemeal",
                payload=payload,
                auth=f"Bearer {self.onou_token}"
            )

        except OnouError as exc:

            if exc.status not in (401, 403):
                raise

            await self.login_onou(force=True)

            return await self.request(
                "POST",
                f"{self.onou_base}/reservemeal",
                payload=payload,
                auth=f"Bearer {self.onou_token}"
            )

    async def close(self):
        await self.client.aclose()
