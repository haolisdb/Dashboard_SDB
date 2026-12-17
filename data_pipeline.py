import asyncio
import concurrent.futures
import os
import pickle
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional
from zoneinfo import ZoneInfo

import httpx
import pandas as pd

BASE_URL = "https://klinikare.com/api/v1/gestiona"

try:
    MADRID_TZ = ZoneInfo("Europe/Madrid")
except Exception:
    MADRID_TZ = timezone(timedelta(hours=1))

CACHE_SCHEMA_VERSION = 2
CACHE_TTL_HOURS = 2
FORCE_COOLDOWN_SEC = 15
ROLLING_DAYS = 90
RECONCILE_DAYS = 14

CACHE_DIR = os.environ.get("CACHE_DIR", "cache")
PATIENTS_SNAP_PATH = os.path.join(CACHE_DIR, "history_patients.parquet")
PAYMENTS_SNAP_PATH = os.path.join(CACHE_DIR, "history_payments.parquet")
DASHBOARD_CACHE_PATH = os.path.join(CACHE_DIR, "dashboard_cache.pkl")
META_PATH = os.path.join(CACHE_DIR, "sync_meta.pkl")

PALETTE = [
    "#1B4965", "#2A9D8F", "#E76F51", "#E9C46A",
    "#5FA8D3", "#7209B7", "#F4A261", "#457B9D", "#264653"
]

MONTHS_ES = [
    "Ene", "Feb", "Mar", "Abr", "May", "Jun",
    "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"
]

DIAS_ES = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]

CLINIC_MAP = {
    "D80ECCA3-2ECB-4097-80BD-9F6802150707": "CENTRAL",
    "F495B2C7-5C63-40E5-A07F-D77417CFDADD": "LEYVA",
    "AB887DBE-708E-4E4F-B263-D40085B27B4F": "LUCERO",
}

PATIENT_COLS = [
    "id", "created_at", "clinic",
    "referrer.name", "patient_referrer.first_name"
]

PAYMENT_COLS = [
    "id", "patient_id", "created_at", "effective_date",
    "amount", "clinic_id", "state"
]


def now_madrid() -> datetime:
    return datetime.now(MADRID_TZ)


def today_madrid() -> date:
    return now_madrid().date()


def to_madrid(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).astimezone(MADRID_TZ)
    return dt.astimezone(MADRID_TZ)


def get_secret(key: str, default: str = "") -> str:
    val = os.environ.get(key, "")
    if val:
        return val.strip()
    try:
        import streamlit as st
        if key in st.secrets:
            return str(st.secrets[key]).strip()
    except Exception:
        pass
    return default


def get_api_headers() -> dict:
    kkey = get_secret("KLINIKARE_ACCESS_KEY")
    ksecr = get_secret("KLINIKARE_SECRET_KEY")
    if not kkey or not ksecr:
        raise RuntimeError(
            "Faltan KLINIKARE_ACCESS_KEY / KLINIKARE_SECRET_KEY en Secrets o variables de entorno."
        )
    return {
        "X-ACCESS-KEY": kkey,
        "X-SECRET-ACCESS-KEY": ksecr,
        "Content-Type": "application/octet-stream",
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate",
    }


def get_supabase_cfg() -> Optional[dict]:
    url = get_secret("SUPABASE_URL").rstrip("/")
    key = get_secret("SUPABASE_KEY")
    bucket = get_secret("SUPABASE_BUCKET", "klinikare-cache")
    if url and key:
        return {"url": url, "key": key, "bucket": bucket}
    return None


def _sb_auth_headers(sb_cfg: dict) -> dict:
    key = sb_cfg["key"].strip()
    h = {"apikey": key}
    if not key.startswith("sb_"):
        h["Authorization"] = f"Bearer {key}"
    return h


def _ensure_bucket(sb_cfg: dict):
    try:
        headers = {**_sb_auth_headers(sb_cfg), "Content-Type": "application/json"}
        httpx.post(
            f"{sb_cfg['url']}/storage/v1/bucket",
            headers=headers,
            json={"id": sb_cfg["bucket"], "name": sb_cfg["bucket"], "public": False},
            timeout=15.0,
        )
    except Exception:
        pass


def supabase_download(filename: str, local_path: str, sb_cfg: Optional[dict]) -> bool:
    if not sb_cfg:
        return False
    url = f"{sb_cfg['url']}/storage/v1/object/{sb_cfg['bucket']}/{filename}"
    try:
        resp = httpx.get(url, headers=_sb_auth_headers(sb_cfg), timeout=30.0)
        if resp.status_code == 200 and resp.content:
            os.makedirs(os.path.dirname(local_path), exist_ok=True)
            tmp = local_path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(resp.content)
            os.replace(tmp, local_path)
            return True
    except Exception:
        pass
    return False


def supabase_upload(local_path: str, filename: str, sb_cfg: Optional[dict]) -> bool:
    if not sb_cfg or not os.path.exists(local_path):
        return False
    url = f"{sb_cfg['url']}/storage/v1/object/{sb_cfg['bucket']}/{filename}"
    headers = {
        **_sb_auth_headers(sb_cfg),
        "Content-Type": "application/octet-stream",
        "x-upsert": "true",
    }
    try:
        with open(local_path, "rb") as f:
            raw = f.read()
        resp = httpx.post(url, headers=headers, content=raw, timeout=60.0)
        if resp.status_code in (400, 404):
            _ensure_bucket(sb_cfg)
            resp = httpx.post(url, headers=headers, content=raw, timeout=60.0)
        return 200 <= resp.status_code < 300
    except Exception:
        return False


def _ensure_local_file(filename: str, local_path: str, sb_cfg: Optional[dict]) -> bool:
    if os.path.exists(local_path):
        return True
    return supabase_download(filename, local_path, sb_cfg)


def map_clinic(clinic_id: Optional[str], fallback: Optional[str]) -> str:
    if clinic_id in CLINIC_MAP:
        return CLINIC_MAP[clinic_id]
    return fallback if pd.notna(fallback) and str(fallback).strip() else "DESCONOCIDA"


def ref_map(series: pd.Series) -> pd.Series:
    s = series.fillna("OTROS").astype(str).str.strip()
    s = s.replace({"": "OTROS", "<NA>": "OTROS", "None": "OTROS", "nan": "OTROS"})
    mapping = {
        "SITIO WEB": "INTERNET",
        "SITIOWEB": "INTERNET",
        "GOOGLE": "INTERNET",
        "GOOGLE ADS": "INTERNET",
        "GOOGLE MAPS": "INTERNET",
        "YOUTUBE": "INTERNET",
        "VECINA": "VECINO",
        "BARRIO": "VECINO",
        "FACEBOOK": "FACEBOOK ADS",
        "CAMPAÑA": "FACEBOOK ADS",
        "FACE": "FACEBOOK ADS",
        "FAMILIAR": "EMPLEADO",
    }
    return s.replace(mapping)


def _trim_cols(df: Optional[pd.DataFrame], cols: list[str]) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame({c: pd.Series(dtype="string") for c in cols})
    out = df.copy()
    for col in cols:
        if col not in out.columns:
            out[col] = pd.NA
    return out[cols].astype("string")


def trim_patients(df: Optional[pd.DataFrame]) -> pd.DataFrame:
    return _trim_cols(df, PATIENT_COLS)


def trim_payments(df: Optional[pd.DataFrame]) -> pd.DataFrame:
    return _trim_cols(df, PAYMENT_COLS)


def parse_api_json(payload: dict) -> pd.DataFrame:
    res = payload.get("result")
    if not res:
        return pd.DataFrame()
    return pd.json_normalize(res)


async def single_retry_get(client: httpx.AsyncClient, spec: dict, headers: dict, max_retries: int = 4) -> dict:
    wait_times = [2, 5, 10, 20]
    url = f"{BASE_URL}{spec['endpoint']}"
    for attempt in range(max_retries):
        try:
            resp = await client.get(url, params=spec["query"], headers=headers, timeout=90.0)
            if resp.status_code == 429 or resp.status_code >= 500:
                ra = resp.headers.get("retry-after")
                pause = float(ra) if ra and ra.replace(".", "", 1).isdigit() else wait_times[attempt]
                await asyncio.sleep(pause)
                continue
            resp.raise_for_status()
            return resp.json()
        except Exception:
            if attempt == max_retries - 1:
                raise
            await asyncio.sleep(wait_times[attempt])
    raise RuntimeError(f"Error al consultar {spec['endpoint']} tras {max_retries} intentos.")


async def paced_wave_fetch(
    req_specs: list[dict],
    headers: dict,
    batch_size: int = 2,
    wave_interval: float = 1.2,
    on_step: Optional[Callable[[int, int, str], None]] = None,
) -> list[dict]:
    n_total = len(req_specs)
    results: list[Optional[dict]] = [None] * n_total
    done_n = 0

    limits = httpx.Limits(max_connections=batch_size, max_keepalive_connections=batch_size)
    async with httpx.AsyncClient(limits=limits) as client:
        for start_idx in range(0, n_total, batch_size):
            t0 = time.monotonic()
            batch_indices = list(range(start_idx, min(start_idx + batch_size, n_total)))

            async def _fetch_one(idx: int):
                spec = req_specs[idx]
                url = f"{BASE_URL}{spec['endpoint']}"
                try:
                    resp = await client.get(url, params=spec["query"], headers=headers, timeout=90.0)
                    if 200 <= resp.status_code < 300:
                        return idx, resp.json(), False
                    return idx, None, True
                except Exception:
                    return idx, None, True

            wave_res = await asyncio.gather(*[_fetch_one(i) for i in batch_indices])

            failed_indices = []
            for idx, data, is_err in wave_res:
                if is_err:
                    failed_indices.append(idx)
                else:
                    results[idx] = data

            for idx in failed_indices:
                results[idx] = await single_retry_get(client, req_specs[idx], headers)

            done_n += len(batch_indices)
            if on_step:
                on_step(done_n, n_total, req_specs[batch_indices[-1]]["label"])

            if start_idx + batch_size < n_total:
                elapsed = time.monotonic() - t0
                if elapsed < wave_interval:
                    await asyncio.sleep(wave_interval - elapsed)

    return results  # type: ignore


def _run_coro_safe(coro):
    try:
        asyncio.get_running_loop()
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            return ex.submit(asyncio.run, coro).result()
    except RuntimeError:
        return asyncio.run(coro)


def load_sync_meta(sb_cfg: Optional[dict] = None) -> dict:
    _ensure_local_file("sync_meta.pkl", META_PATH, sb_cfg)
    if os.path.exists(META_PATH):
        try:
            with open(META_PATH, "rb") as f:
                return pickle.load(f)
        except Exception:
            pass
    return {"last_reconcile": None}


def save_sync_meta(meta: dict, sb_cfg: Optional[dict] = None):
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = META_PATH + ".tmp"
    with open(tmp, "wb") as f:
        pickle.dump(meta, f)
    os.replace(tmp, META_PATH)
    supabase_upload(META_PATH, "sync_meta.pkl", sb_cfg)


def load_patients_snapshot(sb_cfg: Optional[dict] = None) -> tuple[pd.DataFrame, date]:
    end_all = today_madrid()
    hist_df = trim_patients(None)

    if _ensure_local_file("history_patients.parquet", PATIENTS_SNAP_PATH, sb_cfg):
        try:
            hist_df = trim_patients(pd.read_parquet(PATIENTS_SNAP_PATH))
        except Exception:
            pass
    elif os.path.exists("history_patients.parquet"):
        try:
            hist_df = trim_patients(pd.read_parquet("history_patients.parquet"))
        except Exception:
            pass
    elif os.path.exists("history_patients.rds"):
        try:
            import pyreadr
            rds = pyreadr.read_r("history_patients.rds")
            raw = rds["data"] if "data" in rds else next(iter(rds.values()))
            hist_df = trim_patients(raw)
        except Exception:
            pass

    start_all = date(2018, 1, 1)
    if not hist_df.empty:
        max_dt = pd.to_datetime(hist_df["created_at"], errors="coerce").max()
        if pd.notna(max_dt):
            rolling_floor = end_all - timedelta(days=ROLLING_DAYS)
            start_all = max(date(2018, 1, 1), min(max_dt.date() - timedelta(days=7), rolling_floor))

    return hist_df, start_all


def load_payments_snapshot(sb_cfg: Optional[dict] = None) -> tuple[pd.DataFrame, date]:
    end_all = today_madrid()
    hist_df = trim_payments(None)

    if _ensure_local_file("history_payments.parquet", PAYMENTS_SNAP_PATH, sb_cfg):
        try:
            hist_df = trim_payments(pd.read_parquet(PAYMENTS_SNAP_PATH))
        except Exception:
            pass

    start_all = date(2018, 1, 1)
    if not hist_df.empty:
        max_dt = pd.to_datetime(hist_df["effective_date"], errors="coerce").max()
        if pd.notna(max_dt):
            rolling_floor = end_all - timedelta(days=ROLLING_DAYS)
            start_all = max(date(2018, 1, 1), min(max_dt.date() - timedelta(days=7), rolling_floor))

    return hist_df, start_all


def save_patients_snapshot(patients_df: pd.DataFrame, sb_cfg: Optional[dict] = None):
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp_path = PATIENTS_SNAP_PATH + ".tmp"
    trim_patients(patients_df).to_parquet(tmp_path, index=False)
    os.replace(tmp_path, PATIENTS_SNAP_PATH)
    supabase_upload(PATIENTS_SNAP_PATH, "history_patients.parquet", sb_cfg)


def save_payments_snapshot(payments_df: pd.DataFrame, sb_cfg: Optional[dict] = None):
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp_path = PAYMENTS_SNAP_PATH + ".tmp"
    trim_payments(payments_df).to_parquet(tmp_path, index=False)
    os.replace(tmp_path, PAYMENTS_SNAP_PATH)
    supabase_upload(PAYMENTS_SNAP_PATH, "history_payments.parquet", sb_cfg)


def save_dashboard_cache(payload: dict, sb_cfg: Optional[dict] = None):
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp_path = DASHBOARD_CACHE_PATH + ".tmp"
    bundle = {
        "schema_version": CACHE_SCHEMA_VERSION,
        "updated_at": now_madrid(),
        "data": payload,
    }
    with open(tmp_path, "wb") as f:
        pickle.dump(bundle, f, protocol=pickle.HIGHEST_PROTOCOL)
    os.replace(tmp_path, DASHBOARD_CACHE_PATH)
    supabase_upload(DASHBOARD_CACHE_PATH, "dashboard_cache.pkl", sb_cfg)


def load_dashboard_cache(sb_cfg: Optional[dict] = None) -> Optional[dict]:
    if sb_cfg is None:
        sb_cfg = get_supabase_cfg()
    _ensure_local_file("dashboard_cache.pkl", DASHBOARD_CACHE_PATH, sb_cfg)
    if not os.path.exists(DASHBOARD_CACHE_PATH):
        return None
    try:
        with open(DASHBOARD_CACHE_PATH, "rb") as f:
            bundle = pickle.load(f)
        if not isinstance(bundle, dict) or bundle.get("schema_version") != CACHE_SCHEMA_VERSION:
            return None
        if "updated_at" in bundle:
            bundle["updated_at"] = to_madrid(bundle["updated_at"])
        return bundle
    except Exception:
        return None


def build_date_ranges(start_all: date, end_all: date) -> list[tuple[date, date]]:
    ranges = []
    cur = pd.Timestamp(start_all)
    end_ts = pd.Timestamp(end_all)
    while cur <= end_ts:
        nxt = min(cur + pd.DateOffset(months=3) - pd.Timedelta(days=1), end_ts)
        ranges.append((cur.date(), nxt.date()))
        cur = cur + pd.DateOffset(months=3)
    return ranges


def annual_total(df: pd.DataFrame, value_col: str, date_col: str) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame(columns=["year", value_col])
    d = df.copy()
    d["year"] = pd.to_datetime(d[date_col]).dt.year
    return d.groupby("year", as_index=False)[value_col].sum().sort_values("year")


def annual_by_clinic(df: pd.DataFrame, value_col: str, date_col: str) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame(columns=["year", "name", value_col])
    d = df.copy()
    d["year"] = pd.to_datetime(d[date_col]).dt.year
    return (
        d.groupby(["year", "clinic_name"], as_index=False)[value_col]
        .sum()
        .rename(columns={"clinic_name": "name"})
        .sort_values(["name", "year"])
    )


def monthly_pivot(df: pd.DataFrame, value_col: str, date_col: str) -> pd.DataFrame:
    out = pd.DataFrame({"month": list(range(1, 13))})
    if df.empty:
        return out
    d = df.copy()
    dt = pd.to_datetime(d[date_col])
    d["year"] = dt.dt.year
    d["month"] = dt.dt.month
    m = d.groupby(["year", "month"], as_index=False)[value_col].sum()
    for y in sorted(m["year"].unique()):
        sub = m[m["year"] == y][["month", value_col]].rename(columns={value_col: f"Año {y}"})
        out = out.merge(sub, on="month", how="left")
    return out


def monthly_pivot_by_clinic(
    df: pd.DataFrame,
    value_col: str,
    date_col: str,
    clinics: tuple[str, ...] = ("CENTRAL", "LUCERO", "LEYVA"),
) -> pd.DataFrame:
    out = pd.MultiIndex.from_product([range(1, 13), clinics], names=["month", "clinic_name"]).to_frame(index=False)
    if df.empty:
        return out
    d = df.copy()
    dt = pd.to_datetime(d[date_col])
    d["year"] = dt.dt.year
    d["month"] = dt.dt.month
    m = d.groupby(["year", "month", "clinic_name"], as_index=False)[value_col].sum()
    for y in sorted(m["year"].unique()):
        sub = m[m["year"] == y][["month", "clinic_name", value_col]].rename(columns={value_col: f"Año {y}"})
        out = out.merge(sub, on=["month", "clinic_name"], how="left")
    return out.sort_values(["clinic_name", "month"]).reset_index(drop=True)


def scope_data_by_clinics(ds: dict, allowed_clinics: list[str]) -> dict:
    if not allowed_clinics or "*" in allowed_clinics:
        return ds

    allowed = set(allowed_clinics)
    clinics_tuple = tuple(sorted(allowed))

    ing_cal = ds["ingresos_calendario"]
    ing_cal = ing_cal[ing_cal["clinic_name"].isin(allowed)].copy()

    pv_cal = ds["primera_calendario"]
    pv_cal = pv_cal[pv_cal["clinic_name"].isin(allowed)].copy()

    pf_cal = ds["primera_fact_cal"]
    pf_cal = pf_cal[pf_cal["clinic_name"].isin(allowed)].copy()

    wd_cli = ds["weekday_clinic"]
    wd_cli = wd_cli[wd_cli["name"].isin(allowed)].copy()
    wd_tot = wd_cli.groupby("weekdays", observed=False, as_index=False)["Primeras"].sum()

    hr_cli = ds["horas_clinic"]
    hr_cli = hr_cli[hr_cli["name"].isin(allowed)].copy()
    hr_tot = hr_cli.groupby("hour", as_index=False)["Primeras"].sum()

    whc = ds["weekday_horas_c"].copy()
    keep_cols = ["weekday", "hour"] + [c for c in whc.columns if c in allowed]
    whc = whc[keep_cols]
    clinic_cols = [c for c in whc.columns if c not in ("weekday", "hour")]
    wh_tot = whc[["weekday", "hour"]].copy()
    wh_tot["Primeras"] = whc[clinic_cols].sum(axis=1) if clinic_cols else 0

    pat_ref = ds["pacientes_referidor"]
    pat_ref = pat_ref[pat_ref["clinic_name"].isin(allowed)].copy()

    fact_ref = ds["facturacion_referidor"]
    fact_ref = fact_ref[fact_ref["clinic_name"].isin(allowed)].copy()

    fact_tp = ds["facturacion_tipo_paciente"]
    fact_tp = fact_tp[fact_tp["clinic_name"].isin(allowed)].copy()

    camp_cli = ds["eficiente_campana_ano_clinica"]
    camp_cli = camp_cli[camp_cli["name"].isin(allowed)].copy()
    camp_tot = camp_cli.groupby(["Año", "Mes", "Fecha"], as_index=False)["n"].sum() if not camp_cli.empty else ds["eficiente_campana_ano"].iloc[0:0].copy()

    new_vs_ret = ds["new_vs_ret_daily"]
    new_vs_ret = new_vs_ret[new_vs_ret["clinic_name"].isin(allowed)].copy()

    cohort_agg = ds["cohort_agg"]
    cohort_agg = cohort_agg[cohort_agg["clinic_name"].isin(allowed)].copy()

    capt_cal = ds["captacion_calidad"]
    capt_cal = capt_cal[capt_cal["clinic_name"].isin(allowed)].copy()

    return {
        "ingresos_calendario": ing_cal,
        "primera_calendario": pv_cal,
        "primera_fact_cal": pf_cal,
        "ingresos_anual_total": annual_total(ing_cal, "Facturado", "effective_date"),
        "primera_anual_total": annual_total(pv_cal, "n", "created_at"),
        "ingresos_anual_clinica": annual_by_clinic(ing_cal, "Facturado", "effective_date"),
        "primera_anual_clinica": annual_by_clinic(pv_cal, "n", "created_at"),
        "ingresos_m_total": monthly_pivot(ing_cal, "Facturado", "effective_date"),
        "primera_m_total": monthly_pivot(pv_cal, "n", "created_at"),
        "primera_fact_m_total": monthly_pivot(pf_cal, "Facturado", "created_at"),
        "ingresos_m_clinica": monthly_pivot_by_clinic(ing_cal, "Facturado", "effective_date", clinics=clinics_tuple),
        "primera_m_clinica": monthly_pivot_by_clinic(pv_cal, "n", "created_at", clinics=clinics_tuple),
        "primera_fact_m_clinica": monthly_pivot_by_clinic(pf_cal, "Facturado", "created_at", clinics=clinics_tuple),
        "weekday": wd_tot,
        "weekday_clinic": wd_cli,
        "horas": hr_tot,
        "horas_clinic": hr_cli,
        "weekday_horas": wh_tot,
        "weekday_horas_c": whc,
        "pacientes_referidor": pat_ref,
        "eficiente_campana_ano": camp_tot,
        "eficiente_campana_ano_clinica": camp_cli,
        "facturacion_referidor": fact_ref,
        "facturacion_tipo_paciente": fact_tp,
        "new_vs_ret_daily": new_vs_ret,
        "cohort_agg": cohort_agg,
        "captacion_calidad": capt_cal,
    }


def fetch_and_prepare_data(
    progress_cb: Optional[Callable[[str, float], None]] = None,
    headers: Optional[dict] = None,
    sb_cfg: Optional[dict] = None,
    force_reconcile: bool = False,
) -> dict:
    def step(msg: str, val: float):
        if progress_cb:
            progress_cb(msg, val)

    if headers is None:
        headers = get_api_headers()
    if sb_cfg is None:
        sb_cfg = get_supabase_cfg()

    end_all = today_madrid()
    meta = load_sync_meta(sb_cfg)

    step("Cargando snapshots históricos desde caché / Supabase...", 0.08)
    hist_patients, start_pat = load_patients_snapshot(sb_cfg)
    hist_payments, start_pay = load_payments_snapshot(sb_cfg)

    last_rec = to_madrid(meta.get("last_reconcile"))
    need_reconcile = force_reconcile or (
        last_rec is not None and (now_madrid() - last_rec).days >= RECONCILE_DAYS
    )
    if need_reconcile:
        start_pat = date(2018, 1, 1)
        start_pay = date(2018, 1, 1)
        step("Ejecutando reconciliación completa periódica (2018 - actual)...", 0.14)

    pat_ranges = build_date_ranges(start_pat, end_all)
    pay_ranges = build_date_ranges(start_pay, end_all)

    patient_specs = [
        {
            "type": "patients",
            "endpoint": "/patients",
            "query": {"from_date": s.strftime("%Y%m%d"), "to_date": e.strftime("%Y%m%d")},
            "label": f"Pacientes {s.strftime('%Y%m%d')}-{e.strftime('%Y%m%d')}",
        }
        for s, e in pat_ranges
    ]
    payment_specs = [
        {
            "type": "payments",
            "endpoint": "/payments",
            "query": {"from_date": s.strftime("%Y%m%d"), "to_date": e.strftime("%Y%m%d")},
            "label": f"Ingresos {s.strftime('%Y%m%d')}-{e.strftime('%Y%m%d')}",
        }
        for s, e in pay_ranges
    ]

    all_specs = patient_specs + payment_specs + [
        {"type": "clinics", "endpoint": "/clinics", "query": {}, "label": "Clínicas"},
    ]

    step(f"Sincronizando de forma incremental ({len(all_specs)} peticiones)...", 0.18)

    def _on_step(done_n: int, total_n: int, lbl: str):
        step(f"Descargando [{done_n}/{total_n}]: {lbl}", 0.18 + 0.62 * (done_n / total_n))

    raw_list = _run_coro_safe(
        paced_wave_fetch(all_specs, headers=headers, batch_size=2, wave_interval=1.2, on_step=_on_step)
    )

    step("Consolidando snapshots y calculando métricas...", 0.82)

    n_pat = len(patient_specs)
    n_pay = len(payment_specs)

    recent_pat_parts = [trim_patients(parse_api_json(raw_list[i])) for i in range(n_pat)]
    non_empty_pat = [df for df in recent_pat_parts if not df.empty]
    recent_patients = pd.concat(non_empty_pat, ignore_index=True) if non_empty_pat else trim_patients(None)

    recent_pay_parts = [trim_payments(parse_api_json(raw_list[n_pat + j])) for j in range(n_pay)]
    non_empty_pay = [df for df in recent_pay_parts if not df.empty]
    recent_payments = pd.concat(non_empty_pay, ignore_index=True) if non_empty_pay else trim_payments(None)

    clinics = parse_api_json(raw_list[n_pat + n_pay])

    pat_to_merge = [df for df in (recent_patients, hist_patients) if not df.empty]
    patients = pd.concat(pat_to_merge, ignore_index=True) if pat_to_merge else trim_patients(None)
    if not patients.empty:
        patients = patients.drop_duplicates(subset=["id"], keep="first").reset_index(drop=True)

    pay_to_merge = [df for df in (recent_payments, hist_payments) if not df.empty]
    payments = pd.concat(pay_to_merge, ignore_index=True) if pay_to_merge else trim_payments(None)
    if not payments.empty:
        payments = payments.drop_duplicates(subset=["id"], keep="first").reset_index(drop=True)

    if clinics.empty:
        clinic_lookup = pd.DataFrame(columns=["clinic_id", "clinic_name_raw"])
    else:
        clinic_lookup = clinics[["id", "name"]].rename(columns={"id": "clinic_id", "name": "clinic_name_raw"})
        clinic_lookup["clinic_id"] = clinic_lookup["clinic_id"].astype("string")

    if patients.empty:
        pacientes = pd.DataFrame(columns=["patient_id", "created_at", "clinic_id", "referidor", "patient_type", "clinic_name"])
    else:
        pacientes = pd.DataFrame({
            "patient_id": patients["id"].astype("string"),
            "created_at": pd.to_datetime(patients["created_at"], errors="coerce"),
            "clinic_id": patients["clinic"].astype("string"),
            "referidor": patients["referrer.name"],
            "patient_type": patients["patient_referrer.first_name"].apply(
                lambda x: str(x) if pd.notna(x) and str(x) in ("UCAM", "O2", "LINEA DE PAGO") else "SDB"
            ),
        }).merge(clinic_lookup, on="clinic_id", how="left")
        pacientes["clinic_name"] = [map_clinic(cid, fb) for cid, fb in zip(pacientes["clinic_id"], pacientes["clinic_name_raw"])]

    if payments.empty:
        ingresos = pd.DataFrame(columns=["id", "patient_id", "effective_date", "amount", "clinic_id", "state", "clinic_name"])
    else:
        ingresos = pd.DataFrame({
            "id": payments["id"].astype("string"),
            "patient_id": payments["patient_id"].astype("string"),
            "effective_date": pd.to_datetime(payments["effective_date"], errors="coerce").dt.date,
            "amount": pd.to_numeric(payments["amount"], errors="coerce"),
            "clinic_id": payments["clinic_id"].astype("string"),
            "state": payments["state"].astype("string"),
        }).merge(clinic_lookup, on="clinic_id", how="left")
        ingresos["clinic_name"] = [map_clinic(cid, fb) for cid, fb in zip(ingresos["clinic_id"], ingresos["clinic_name_raw"])]

    cutoff_2018 = date(2018, 1, 1)
    pacientes["created_date"] = pd.to_datetime(pacientes["created_at"], errors="coerce").dt.date
    pacientes_2018 = pacientes[pacientes["created_date"].notna() & (pacientes["created_date"] >= cutoff_2018)].copy()
    ingresos_2018 = ingresos[ingresos["effective_date"].notna() & (ingresos["effective_date"] >= cutoff_2018) & (ingresos["state"] == "PA")].copy()

    pa_ing = ingresos[ingresos["state"] == "PA"][["patient_id", "effective_date", "amount"]]
    pacientes_ingresos = pacientes_2018[["patient_id", "created_date", "clinic_id", "clinic_name"]].merge(
        pa_ing, on="patient_id", how="left"
    )
    pacientes_ingresos["diif_time"] = (
        pd.to_datetime(pacientes_ingresos["effective_date"]) - pd.to_datetime(pacientes_ingresos["created_date"])
    ).dt.days
    pacientes_ingresos = pacientes_ingresos[
        (pacientes_ingresos["created_date"] >= cutoff_2018)
        & (pacientes_ingresos["diif_time"].notna())
        & (pacientes_ingresos["diif_time"] <= 182)
    ].copy()

    pat_ref_type = patients[["id", "patient_referrer.first_name"]].rename(columns={"id": "patient_id"})
    pat_ref_type["patient_id"] = pat_ref_type["patient_id"].astype("string")
    facturacion_tipo_paciente = ingresos_2018.merge(pat_ref_type, on="patient_id", how="left")
    facturacion_tipo_paciente["patient_referrer.first_name"] = facturacion_tipo_paciente[
        "patient_referrer.first_name"
    ].apply(lambda x: str(x) if pd.notna(x) and str(x) in ("UCAM", "O2", "LINEA DE PAGO") else "SDB")

    ingresos_calendario = (
        ingresos_2018.groupby(["effective_date", "clinic_name"], as_index=False)["amount"]
        .sum()
        .rename(columns={"amount": "Facturado"})
    )
    primera_calendario = (
        pacientes_2018.groupby(["created_date", "clinic_name"], as_index=False)
        .size()
        .rename(columns={"created_date": "created_at", "size": "n"})
    )
    primera_fact_cal = (
        pacientes_ingresos.groupby(["created_date", "clinic_name"], as_index=False)["amount"]
        .sum()
        .rename(columns={"created_date": "created_at", "amount": "Facturado"})
    )

    pv_freq = pacientes[pacientes["created_at"] >= pd.Timestamp("2020-01-01")].copy()
    pv_freq["wday_idx"] = pv_freq["created_at"].dt.dayofweek
    pv_freq["weekdays"] = pd.Categorical(
        pv_freq["wday_idx"].map(lambda i: DIAS_ES[i]), categories=DIAS_ES, ordered=True
    )
    pv_freq["weekday"] = pv_freq["weekdays"]
    pv_freq["hour"] = pv_freq["created_at"].dt.hour

    weekday_df = pv_freq.groupby("weekdays", observed=False, as_index=False).size().rename(columns={"size": "Primeras"})
    weekday_clinic_df = (
        pv_freq.groupby(["weekdays", "clinic_name"], observed=False, as_index=False)
        .size()
        .rename(columns={"clinic_name": "name", "size": "Primeras"})
    )
    horas_df = pv_freq.groupby("hour", as_index=False).size().rename(columns={"size": "Primeras"})
    horas_clinic_df = (
        pv_freq.groupby(["hour", "clinic_name"], as_index=False)
        .size()
        .rename(columns={"clinic_name": "name", "size": "Primeras"})
    )
    weekday_horas_df = (
        pv_freq.groupby(["weekday", "hour"], observed=False, as_index=False)
        .size()
        .rename(columns={"size": "Primeras"})
    )
    if pv_freq.empty:
        weekday_horas_c_df = pd.DataFrame(columns=["weekday", "hour"])
    else:
        weekday_horas_c_df = (
            pv_freq.groupby(["weekday", "hour", "clinic_name"], observed=False, as_index=False)
            .size()
            .pivot(index=["weekday", "hour"], columns="clinic_name", values="size")
            .fillna(0)
            .reset_index()
        )

    pacientes_referidor = pacientes[pacientes["created_date"].notna()].copy()
    pacientes_referidor["date"] = pacientes_referidor["created_date"]
    pacientes_referidor["referidor"] = ref_map(pacientes_referidor["referidor"])
    pacientes_referidor = (
        pacientes_referidor.groupby(["date", "referidor", "clinic_name"], as_index=False)
        .size()
        .rename(columns={"size": "n"})
    )

    camp_mask = pacientes_referidor["referidor"].isin(["FACEBOOK ADS", "INTERNET", "TIKTOK"])
    camp_base = pacientes_referidor[camp_mask].copy()
    if camp_base.empty:
        eficiente_campana_ano = pd.DataFrame(columns=["Año", "Mes", "n", "Fecha"])
        eficiente_campana_ano_clinica = pd.DataFrame(columns=["Año", "Mes", "name", "n", "Fecha"])
    else:
        camp_dt = pd.to_datetime(camp_base["date"])
        camp_base["Año"] = camp_dt.dt.year
        camp_base["Mes"] = camp_dt.dt.month
        camp_base = camp_base[camp_base["Año"] >= 2020]

        eficiente_campana_ano = camp_base.groupby(["Año", "Mes"], as_index=False)["n"].sum()
        eficiente_campana_ano["Fecha"] = [
            f"{y}-{m:02d}" for y, m in zip(eficiente_campana_ano["Año"], eficiente_campana_ano["Mes"])
        ]

        eficiente_campana_ano_clinica = (
            camp_base.groupby(["Año", "Mes", "clinic_name"], as_index=False)["n"]
            .sum()
            .rename(columns={"clinic_name": "name"})
        )
        eficiente_campana_ano_clinica["Fecha"] = [
            f"{y}-{m:02d}" for y, m in zip(eficiente_campana_ano_clinica["Año"], eficiente_campana_ano_clinica["Mes"])
        ]

    pat_ref_name = patients[["id", "referrer.name"]].rename(columns={"id": "patient_id"})
    pat_ref_name["patient_id"] = pat_ref_name["patient_id"].astype("string")
    facturacion_referidor = ingresos_2018.merge(pat_ref_name, on="patient_id", how="left")
    facturacion_referidor["date"] = facturacion_referidor["effective_date"]
    facturacion_referidor["referidor"] = ref_map(facturacion_referidor["referrer.name"])
    facturacion_referidor = (
        facturacion_referidor.groupby(["date", "referidor", "clinic_name"], as_index=False)["amount"]
        .sum()
    )

    step("Calculando análisis de cohortes, LTV y flujo de captación...", 0.88)

    if ingresos_2018.empty:
        new_vs_ret_daily = pd.DataFrame(columns=["effective_date", "clinic_name", "tipo_cliente", "amount"])
    else:
        pat_cd = pacientes[["patient_id", "created_date"]].drop_duplicates(subset=["patient_id"])
        nvr = ingresos_2018.merge(pat_cd, on="patient_id", how="left")
        nvr["days_since"] = (
            pd.to_datetime(nvr["effective_date"]) - pd.to_datetime(nvr["created_date"])
        ).dt.days
        nvr["tipo_cliente"] = nvr["days_since"].apply(
            lambda d: "Nuevos (<=90d)" if pd.notna(d) and 0 <= d <= 90 else "Recurrentes (>90d)"
        )
        new_vs_ret_daily = (
            nvr.groupby(["effective_date", "clinic_name", "tipo_cliente"], as_index=False)["amount"]
            .sum()
        )

    if pacientes_2018.empty:
        cohort_agg = pd.DataFrame(columns=[
            "cohort_year", "clinic_name", "n_patients", "n_paid",
            "rev_0_1m", "rev_1_3m", "rev_3_6m", "rev_6_12m", "rev_12m_plus", "rev_total"
        ])
        captacion_calidad = pd.DataFrame(columns=[
            "date", "clinic_name", "referidor", "patient_type", "convertido", "n_patients", "n_paid", "amount_total"
        ])
    else:
        p_base = pacientes_2018[["patient_id", "created_date", "clinic_name", "referidor", "patient_type"]].copy()
        p_base["referidor"] = ref_map(p_base["referidor"])
        p_base["cohort_year"] = pd.to_datetime(p_base["created_date"]).dt.year

        p_pay = p_base[["patient_id", "created_date"]].merge(pa_ing, on="patient_id", how="inner")
        p_pay["diff_d"] = (
            pd.to_datetime(p_pay["effective_date"]) - pd.to_datetime(p_pay["created_date"])
        ).dt.days.fillna(0)
        p_pay = p_pay[p_pay["diff_d"] >= 0]

        p_pay["rev_0_1m"] = p_pay["amount"].where(p_pay["diff_d"] <= 30, 0.0)
        p_pay["rev_1_3m"] = p_pay["amount"].where((p_pay["diff_d"] > 30) & (p_pay["diff_d"] <= 90), 0.0)
        p_pay["rev_3_6m"] = p_pay["amount"].where((p_pay["diff_d"] > 90) & (p_pay["diff_d"] <= 180), 0.0)
        p_pay["rev_6_12m"] = p_pay["amount"].where((p_pay["diff_d"] > 180) & (p_pay["diff_d"] <= 365), 0.0)
        p_pay["rev_12m_plus"] = p_pay["amount"].where(p_pay["diff_d"] > 365, 0.0)

        pat_rev = p_pay.groupby("patient_id", as_index=False).agg(
            rev_0_1m=("rev_0_1m", "sum"),
            rev_1_3m=("rev_1_3m", "sum"),
            rev_3_6m=("rev_3_6m", "sum"),
            rev_6_12m=("rev_6_12m", "sum"),
            rev_12m_plus=("rev_12m_plus", "sum"),
            rev_total=("amount", "sum"),
        )

        p_full = p_base.merge(pat_rev, on="patient_id", how="left").fillna({
            "rev_0_1m": 0.0, "rev_1_3m": 0.0, "rev_3_6m": 0.0,
            "rev_6_12m": 0.0, "rev_12m_plus": 0.0, "rev_total": 0.0,
        })
        p_full["has_paid"] = (p_full["rev_total"] > 0).astype(int)
        p_full["convertido"] = p_full["has_paid"].map({1: "Con Pago", 0: "Sin Pago"})

        cohort_agg = (
            p_full.groupby(["cohort_year", "clinic_name"], as_index=False)
            .agg(
                n_patients=("patient_id", "count"),
                n_paid=("has_paid", "sum"),
                rev_0_1m=("rev_0_1m", "sum"),
                rev_1_3m=("rev_1_3m", "sum"),
                rev_3_6m=("rev_3_6m", "sum"),
                rev_6_12m=("rev_6_12m", "sum"),
                rev_12m_plus=("rev_12m_plus", "sum"),
                rev_total=("rev_total", "sum"),
            )
            .sort_values(["cohort_year", "clinic_name"])
        )

        captacion_calidad = (
            p_full.groupby(["created_date", "clinic_name", "referidor", "patient_type", "convertido"], as_index=False)
            .agg(
                n_patients=("patient_id", "count"),
                n_paid=("has_paid", "sum"),
                amount_total=("rev_total", "sum"),
            )
            .rename(columns={"created_date": "date"})
        )

    result_dict = {
        "ingresos_calendario": ingresos_calendario,
        "primera_calendario": primera_calendario,
        "primera_fact_cal": primera_fact_cal,
        "ingresos_anual_total": annual_total(ingresos_calendario, "Facturado", "effective_date"),
        "primera_anual_total": annual_total(primera_calendario, "n", "created_at"),
        "ingresos_anual_clinica": annual_by_clinic(ingresos_calendario, "Facturado", "effective_date"),
        "primera_anual_clinica": annual_by_clinic(primera_calendario, "n", "created_at"),
        "ingresos_m_total": monthly_pivot(ingresos_calendario, "Facturado", "effective_date"),
        "primera_m_total": monthly_pivot(primera_calendario, "n", "created_at"),
        "primera_fact_m_total": monthly_pivot(primera_fact_cal, "Facturado", "created_at"),
        "ingresos_m_clinica": monthly_pivot_by_clinic(ingresos_calendario, "Facturado", "effective_date"),
        "primera_m_clinica": monthly_pivot_by_clinic(primera_calendario, "n", "created_at"),
        "primera_fact_m_clinica": monthly_pivot_by_clinic(primera_fact_cal, "Facturado", "created_at"),
        "weekday": weekday_df,
        "weekday_clinic": weekday_clinic_df,
        "horas": horas_df,
        "horas_clinic": horas_clinic_df,
        "weekday_horas": weekday_horas_df,
        "weekday_horas_c": weekday_horas_c_df,
        "pacientes_referidor": pacientes_referidor,
        "eficiente_campana_ano": eficiente_campana_ano,
        "eficiente_campana_ano_clinica": eficiente_campana_ano_clinica,
        "facturacion_referidor": facturacion_referidor,
        "facturacion_tipo_paciente": facturacion_tipo_paciente,
        "new_vs_ret_daily": new_vs_ret_daily,
        "cohort_agg": cohort_agg,
        "captacion_calidad": captacion_calidad,
    }

    step("Guardando snapshots en disco y Supabase...", 0.94)
    save_patients_snapshot(patients, sb_cfg)
    save_payments_snapshot(payments, sb_cfg)
    save_dashboard_cache(result_dict, sb_cfg)
    if need_reconcile or meta.get("last_reconcile") is None:
        meta["last_reconcile"] = now_madrid()
        save_sync_meta(meta, sb_cfg)

    step("Datos actualizados.", 1.0)
    return result_dict