import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .onou import ProgressOnouClient

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
DAY_NAMES = ["الأحد", "الإثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت"]
MEAL_NAMES = {1: "فطور الصباح", 2: "الغداء", 3: "العشاء"}


def load_config():
    source = CONFIG_PATH if CONFIG_PATH.exists() else ROOT / "config.example.json"
    return json.loads(source.read_text(encoding="utf-8"))


def iso_today():
    return datetime.now(ZoneInfo("Africa/Algiers")).date()


def js_weekday(d):
    return (d.weekday() + 1) % 7


def depot_id(item):
    for key in ("id", "idDepot", "depot_id", "code"):
        if item.get(key) is not None:
            return str(item[key])
    return ""


def meal_plan_for(config, d):
    return config.get("weekly_plan", {}).get(str(js_weekday(d)), {})


def norm(value):
    return " ".join(str(value or "").strip().casefold().replace("ـ", "").split())


def depot_name(item):
    for key in ("nameAR", "nameAr", "nomAr", "depot_ar", "libelleAr", "designationAr",
                "nameFR", "nameFr", "nomFr", "depot_fr", "nom", "libelle", "designation", "name"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def central_depot(depots):
    matches = []
    for item in depots:
        if not isinstance(item, dict):
            continue
        name = norm(depot_name(item))
        if "مركزي" in name or "central" in name or "centrale" in name:
            if depot_id(item):
                matches.append(item)
    unique = {depot_id(x): x for x in matches}
    if len(unique) != 1:
        if not unique:
            raise RuntimeError("لم يظهر المطعم المركزي في قائمة المطاعم التي أعادها ONOU؛ لم يتم الحجز لتجنب اختيار مطعم خاطئ.")
        raise RuntimeError("وجدت عدة مطاعم قد تطابق المطعم المركزي؛ أوقفت الحجز لتجنب اختيار مطعم غير صحيح.")
    return next(iter(unique.values()))


def student_info(profile):
    ind = profile.get("individual") or {}
    dia = profile.get("dia") or {}
    surname = ind.get("nomArabe") or dia.get("individuNomArabe") or ind.get("nomLatin") or dia.get("individuNomLatin") or "غير متوفر"
    given = ind.get("prenomArabe") or dia.get("individuPrenomArabe") or ind.get("prenomLatin") or dia.get("individuPrenomLatin") or "غير متوفر"
    specialty = dia.get("ofLlSpecialiteArabe") or dia.get("ofLlSpecialite") or dia.get("ofLlFiliereArabe") or dia.get("ofLlFiliere") or "غير متوفر"
    return {"name": f"{given} {surname}", "surname": surname, "given": given, "specialty": specialty}


async def run_check_and_book():
    config = load_config()
    days_count = max(1, min(3, int(config.get("days_ahead", 3))))
    client = ProgressOnouClient()
    errors = []
    attempted = []
    report = []
    student = {"name": "غير متوفر", "specialty": "غير متوفر"}
    try:
        await client.login_progress()
        await client.load_profile()
        student = student_info(client.profile)
        depots = await client.depots()
        if not depots:
            raise RuntimeError("لم تُرجع خدمة ONOU أي مطاعم متاحة لهذا الحساب.")
        selected_depot = central_depot(depots)
        selected_depot_id = depot_id(selected_depot)
        selected_depot_name = depot_name(selected_depot) or "المطعم المركزي"
        reservations = await client.reservations()

        existing = set()
        for item in reservations:
            day = str(item.get("date_reserve") or item.get("date") or "")[:10]
            meal = client.reservation_meal_id(item)
            if day and meal:
                existing.add((day, meal))

        today = iso_today()
        desired = []
        groups = {}
        for offset in range(days_count):  # today, tomorrow, day after tomorrow
            d = today + timedelta(days=offset)
            day_iso = d.isoformat()
            plan = meal_plan_for(config, d)
            for meal_id in (1, 2, 3):
                slot = plan.get(str(meal_id), {})
                if not slot.get("enabled", False):
                    continue
                desired.append((day_iso, meal_id))
                if (day_iso, meal_id) not in existing:
                    groups.setdefault(meal_id, []).append(day_iso)

        for meal_id, dates in groups.items():
            for start in range(0, len(dates), 3):
                batch = dates[start:start + 3]
                try:
                    await client.reserve_batch(batch, meal_id, selected_depot_id)
                    attempted.extend((day, meal_id) for day in batch)
                except Exception as exc:
                    errors.append(f"{MEAL_NAMES[meal_id]} ({', '.join(batch)}): {str(exc)[:250]}")

        # Re-read after attempts; only reservations visible from ONOU count as confirmed.
        final_reservations = await client.reservations()
        confirmed = set()
        for item in final_reservations:
            day = str(item.get("date_reserve") or item.get("date") or "")[:10]
            meal = client.reservation_meal_id(item)
            if day and meal:
                confirmed.add((day, meal))

        for day, meal in desired:
            d = datetime.strptime(day, "%Y-%m-%d").date()
            report.append({"date": day, "weekday": DAY_NAMES[js_weekday(d)], "meal": MEAL_NAMES[meal],
                           "confirmed": (day, meal) in confirmed, "was_existing": (day, meal) in existing})
        missing = [{"date": day, "meal": MEAL_NAMES[meal]} for day, meal in desired if (day, meal) not in confirmed]
        return {
            "student": student, "restaurant": selected_depot_name,
            "report": report, "attempted": attempted, "missing": missing,
            "desired_count": len(desired), "confirmed_count": len(desired) - len(missing),
            "all_booked": bool(desired) and len(missing) == 0, "errors": errors,
        }
    except Exception as exc:
        # Keep the student identity in the Telegram report whenever profile retrieval succeeded.
        return {
            "student": student, "restaurant": "المطعم المركزي",
            "report": report, "attempted": attempted, "missing": [],
            "desired_count": len(report), "confirmed_count": sum(1 for x in report if x.get("confirmed")),
            "all_booked": False, "errors": errors + [str(exc)[:300]],
        }
    finally:
        await client.close()
