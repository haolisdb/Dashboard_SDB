import hmac
import io
import json
import threading
from datetime import date, datetime
import pandas as pd
import streamlit as st

from data_pipeline import (
    CACHE_TTL_HOURS,
    DIAS_ES,
    FORCE_COOLDOWN_SEC,
    MONTHS_ES,
    fetch_and_prepare_data,
    get_api_headers,
    get_secret,
    get_supabase_cfg,
    load_dashboard_cache,
    now_madrid,
    scope_data_by_clinics,
    to_madrid,
    today_madrid,
)
from charts import (
    render_annual_bar,
    render_annual_bar_clinic,
    render_bar_timeline,
    render_calendar_heat,
    render_campaign_chart,
    render_channel_bubble,
    render_cohort_conversion,
    render_cohort_ltv_heatmap,
    render_grouped_bar_timeline,
    render_monthly_lines_by_clinic,
    render_monthly_lines_multi,
    render_new_vs_returning,
    render_pace_gauge,
    render_period_compare_bar,
    render_pie,
    render_pie_timeline,
    render_sankey,
    render_simple_bar,
    render_stacked_clinic_timeline,
    render_stacked_total,
    render_weekday_hour_heatmap,
)

today = today_madrid()
cur_year = today.year
year_span = f"2018-{cur_year}"
ytd_start = date(cur_year, 1, 1)
mtd_start = date(cur_year, today.month, 1)
prev_start = date(cur_year - 1, 1, 1)
prev_mtd_start = date(cur_year - 1, today.month, 1)
try:
    prev_end = today.replace(year=cur_year - 1)
except ValueError:
    prev_end = today.replace(year=cur_year - 1, day=28)

st.set_page_config(
    page_title=f"Cuadro de Mando Clínicas | {year_span}",
    page_icon=None,
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ============================================================================
# 企业级 UI 样式表
# ============================================================================
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

html, body, [class*="css"] {
  font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
}

.stApp {
  background-color: #F1F5F9;
  color: #0F172A;
}

#MainMenu, footer, .stDeployButton, [data-testid="stDecoration"] {
  display: none !important;
}
[data-testid="stHeader"] {
  background: transparent;
  height: 0.5rem;
}
.block-container {
  padding-top: 1.25rem !important;
  padding-bottom: 2rem !important;
  max-width: 1500px;
}

.exec-header {
  background-color: #1B4965;
  color: #FFFFFF;
  border-radius: 10px;
  padding: 16px 24px;
  margin-bottom: 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  box-shadow: 0 2px 6px rgba(15, 23, 42, 0.08);
}
.exec-title {
  font-size: 1.22rem;
  font-weight: 700;
  letter-spacing: -0.015em;
  margin: 0;
  color: #FFFFFF;
}
.exec-subtitle {
  font-size: 0.78rem;
  color: rgba(255, 255, 255, 0.80);
  margin-top: 3px;
}

.header-right-info {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.user-pill {
  background: rgba(255, 255, 255, 0.08);
  border: 1px solid rgba(255, 255, 255, 0.16);
  padding: 6px 12px;
  border-radius: 999px;
  font-size: 0.76rem;
  font-weight: 500;
  color: #E2E8F0;
}

.status-badge {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  background: rgba(255, 255, 255, 0.12);
  border: 1px solid rgba(255, 255, 255, 0.18);
  padding: 6px 12px;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 500;
  color: #F8FAFC;
  max-width: 440px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  display: inline-block;
  flex-shrink: 0;
}
.dot-ok { background-color: #34D399; }
.dot-sync { background-color: #FBBF24; }
.dot-err { background-color: #F87171; }

[data-testid="stVerticalBlockBorderWrapper"] {
  background-color: #FFFFFF;
  border: 1px solid #E2E8F0 !important;
  border-radius: 10px !important;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
  padding: 1rem 1.25rem !important;
}

.kpi-card {
  background-color: #FFFFFF;
  border: 1px solid #E2E8F0;
  border-radius: 10px;
  padding: 18px 20px;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
  height: 100%;
}
.kpi-label {
  font-size: 0.74rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: #64748B;
  margin-bottom: 8px;
}
.kpi-value {
  font-size: 1.65rem;
  font-weight: 700;
  color: #0F172A;
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
  margin-bottom: 10px;
}
.kpi-delta {
  display: inline-block;
  font-size: 0.75rem;
  font-weight: 600;
  padding: 3px 9px;
  border-radius: 6px;
  font-variant-numeric: tabular-nums;
}
.delta-pos { background-color: #ECFDF5; color: #047857; }
.delta-neg { background-color: #FEF2F2; color: #B91C1C; }
.delta-neu { background-color: #F1F5F9; color: #475569; }

.locked-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  background-color: #F8FAFC;
  border: 1px dashed #CBD5E1;
  border-radius: 8px;
  padding: 48px 24px;
  min-height: 220px;
}
.locked-title {
  font-size: 0.95rem;
  font-weight: 600;
  color: #334155;
  margin-bottom: 6px;
}
.locked-desc {
  font-size: 0.82rem;
  color: #64748B;
  max-width: 360px;
}

[data-baseweb="tab-list"] {
  gap: 1.4rem;
  border-bottom: 1px solid #CBD5E1;
  margin-bottom: 1rem;
}
[data-baseweb="tab"] {
  font-size: 0.88rem;
  font-weight: 500;
  color: #64748B;
  padding: 10px 2px !important;
  background-color: transparent !important;
}
[data-baseweb="tab"][aria-selected="true"] {
  color: #1B4965 !important;
  font-weight: 600;
}
[data-baseweb="tab-highlight"] {
  background-color: #1B4965 !important;
  height: 2.5px !important;
}

.stButton > button, .stDownloadButton > button {
  border-radius: 8px;
  font-weight: 500;
  font-size: 0.85rem;
  padding: 0.45rem 1rem;
  transition: all 0.15s ease;
}
.stButton > button[kind="primary"] {
  background-color: #1B4965;
  border-color: #1B4965;
}
.stButton > button[kind="primary"]:hover {
  background-color: #13354A;
  border-color: #13354A;
}

.section-caption {
  font-size: 0.74rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: #64748B;
  margin-bottom: 6px;
}

.app-footer {
  margin-top: 2.5rem;
  padding-top: 1rem;
  border-top: 1px solid #E2E8F0;
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 0.76rem;
  color: #64748B;
}
</style>
""", unsafe_allow_html=True)


# ============================================================================
# 多用户角色 & 分诊所权限体系
# ============================================================================
def get_auth_users() -> dict:
    try:
        if "auth_users" in st.secrets:
            raw = st.secrets["auth_users"]
            return {str(k): dict(v) for k, v in raw.items()}
    except Exception:
        pass
    raw_json = get_secret("AUTH_USERS_JSON")
    if raw_json:
        try:
            return json.loads(raw_json)
        except Exception:
            pass
    return {}


def check_auth() -> bool:
    users = get_auth_users()
    app_pwd = get_secret("APP_PASSWORD")

    if users:
        if st.session_state.get("authenticated") and st.session_state.get("user"):
            return True

        st.markdown("<div style='height: 9vh;'></div>", unsafe_allow_html=True)
        _, mid, _ = st.columns([1.15, 1, 1.15])
        with mid:
            with st.container(border=True):
                st.markdown("#### Acceso Corporativo")
                st.caption(f"Cuadro de Mando Clínicas · {year_span} · Autor: Hao Li")
                uname = st.text_input("Usuario", placeholder="Introduce tu usuario")
                pwd = st.text_input("Contraseña", type="password", placeholder="Introduce tu clave")
                if st.button("Iniciar sesión", type="primary", use_container_width=True):
                    u_clean = uname.strip()
                    if u_clean in users:
                        expected_pwd = str(users[u_clean].get("password", ""))
                        if expected_pwd and hmac.compare_digest(pwd, expected_pwd):
                            u_cfg = users[u_clean]
                            st.session_state["authenticated"] = True
                            st.session_state["user"] = {
                                "username": u_clean,
                                "name": str(u_cfg.get("name", u_clean)),
                                "role": str(u_cfg.get("role", "limited")),
                                "allowed": [str(x) for x in u_cfg.get("allowed", [])],
                                "allowed_clinics": [str(x) for x in u_cfg.get("allowed_clinics", ["*"])],
                            }
                            st.rerun()
                    st.error("Usuario o contraseña incorrectos.")
        return False

    if app_pwd:
        if st.session_state.get("authenticated"):
            if "user" not in st.session_state:
                st.session_state["user"] = {
                    "username": "admin", "name": "Hao Li", "role": "full",
                    "allowed": ["*"], "allowed_clinics": ["*"],
                }
            return True

        st.markdown("<div style='height: 9vh;'></div>", unsafe_allow_html=True)
        _, mid, _ = st.columns([1.15, 1, 1.15])
        with mid:
            with st.container(border=True):
                st.markdown("#### Acceso Corporativo")
                st.caption(f"Cuadro de Mando Clínicas · {year_span} · Autor: Hao Li")
                pwd = st.text_input("Contraseña de acceso", type="password", placeholder="Introduce tu clave")
                if st.button("Iniciar sesión", type="primary", use_container_width=True):
                    if hmac.compare_digest(pwd, app_pwd):
                        st.session_state["authenticated"] = True
                        st.session_state["user"] = {
                            "username": "admin", "name": "Hao Li", "role": "full",
                            "allowed": ["*"], "allowed_clinics": ["*"],
                        }
                        st.rerun()
                    else:
                        st.error("Credenciales incorrectas.")
        return False

    st.session_state["user"] = {
        "username": "admin", "name": "Hao Li", "role": "full",
        "allowed": ["*"], "allowed_clinics": ["*"],
    }
    return True


def has_perm(perm_key: str) -> bool:
    u = st.session_state.get("user", {})
    if u.get("role") == "full":
        return True
    allowed = u.get("allowed", [])
    return "*" in allowed or perm_key in allowed


def is_full_access() -> bool:
    return has_perm("*")


def render_locked_card(title: str = ""):
    header_html = f'<div class="locked-title">{title} · Acceso restringido</div>' if title else '<div class="locked-title">Acceso restringido</div>'
    st.markdown(
        f'<div class="locked-card">'
        f'{header_html}'
        f'<div class="locked-desc">Tu usuario no tiene permisos para visualizar este gráfico. Solicita autorización al administrador.</div>'
        f'</div>',
        unsafe_allow_html=True,
    )


if not check_auth():
    st.stop()


# ============================================================================
# 全局缓存与后台增量同步 (马德里时间)
# ============================================================================
@st.cache_resource
def get_shared_state() -> dict:
    sb_cfg = get_supabase_cfg()
    disk = load_dashboard_cache(sb_cfg=sb_cfg)
    return {
        "data": disk["data"] if disk else None,
        "last_updated": to_madrid(disk["updated_at"]) if disk else None,
        "is_syncing": False,
        "sync_msg": "",
        "sync_pct": 0,
        "last_error": None,
        "lock": threading.Lock(),
    }


def trigger_background_sync(force: bool = False) -> str:
    state = get_shared_state()
    with state["lock"]:
        if state["is_syncing"]:
            return "already_running"

        last_upd = to_madrid(state["last_updated"])
        cur_now = now_madrid()

        if not force and last_upd is not None:
            age_h = (cur_now - last_upd).total_seconds() / 3600.0
            if age_h < CACHE_TTL_HOURS:
                return "fresh"

        if force and last_upd is not None:
            secs = (cur_now - last_upd).total_seconds()
            if secs < FORCE_COOLDOWN_SEC:
                return f"cooldown:{int(FORCE_COOLDOWN_SEC - secs)}"

        try:
            headers = get_api_headers()
            sb_cfg = get_supabase_cfg()
        except Exception as e:
            state["last_error"] = str(e)
            return "config_error"

        state["is_syncing"] = True
        state["sync_msg"] = "Iniciando sincronización..."
        state["sync_pct"] = 5
        state["last_error"] = None

    def _on_progress(msg: str, val: float):
        with state["lock"]:
            state["sync_msg"] = msg
            state["sync_pct"] = max(0, min(100, int(round(val * 100))))

    def _worker():
        try:
            new_data = fetch_and_prepare_data(
                progress_cb=_on_progress,
                headers=headers,
                sb_cfg=sb_cfg,
            )
            with state["lock"]:
                state["data"] = new_data
                state["last_updated"] = now_madrid()
                state["sync_msg"] = "Datos actualizados."
                state["sync_pct"] = 100
        except Exception as e:
            with state["lock"]:
                state["last_error"] = str(e)
        finally:
            with state["lock"]:
                state["is_syncing"] = False

    threading.Thread(target=_worker, daemon=True).start()
    return "started"


def fmt_es_int(val: float) -> str:
    return f"{round(val):,}".replace(",", ".")


def fmt_es_pct(pct: float) -> str:
    return f"{pct:+.1f}%".replace(".", ",")


def render_kpi_card(label: str, value: str, delta_text: str, tone: str = "neu"):
    tone_cls = {"pos": "delta-pos", "neg": "delta-neg"}.get(tone, "delta-neu")
    html = (
        f'<div class="kpi-card">'
        f'<div class="kpi-label">{label}</div>'
        f'<div class="kpi-value">{value}</div>'
        f'<span class="kpi-delta {tone_cls}">{delta_text}</span>'
        f'</div>'
    )
    st.markdown(html, unsafe_allow_html=True)


def filter_by_date(df: pd.DataFrame, date_col: str, start_d: date, end_d: date) -> pd.DataFrame:
    if df is None or df.empty:
        return df
    return df[df[date_col].notna() & (df[date_col] >= start_d) & (df[date_col] <= end_d)]


def build_excel_bytes(sheets: dict[str, pd.DataFrame]) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        for name, df in sheets.items():
            safe_name = name[:31]
            df.to_excel(writer, sheet_name=safe_name, index=False)
    buf.seek(0)
    return buf.getvalue()


# ============================================================================
# 初始化或后台静默续期
# ============================================================================
state = get_shared_state()

if state["data"] is not None:
    trigger_background_sync(force=False)
else:
    with st.container(border=True):
        st.markdown("#### Inicialización del Sistema")
        st.caption("Descargando datos desde Klinikare y construyendo modelo analítico. Las próximas cargas serán instantáneas.")
        prog = st.progress(0.0, text="Conectando con el servidor...")
        try:
            headers = get_api_headers()
            sb_cfg = get_supabase_cfg()
            res = fetch_and_prepare_data(
                progress_cb=lambda msg, val: prog.progress(min(max(val, 0.0), 1.0), text=msg),
                headers=headers,
                sb_cfg=sb_cfg,
            )
            with state["lock"]:
                state["data"] = res
                state["last_updated"] = now_madrid()
            st.rerun()
        except Exception as e:
            st.error(f"Error al inicializar datos: {e}")
            st.stop()
        finally:
            prog.empty()


# ============================================================================
# 顶部企业级标题栏（所有登录用户均可刷新）
# ============================================================================
if state["is_syncing"]:
    st.session_state["was_syncing"] = True

run_interval = 2 if state["is_syncing"] else None
auth_enabled = bool(get_auth_users() or get_secret("APP_PASSWORD"))
current_user = st.session_state.get("user", {})


@st.fragment(run_every=run_interval)
def render_header_bar():
    with state["lock"]:
        is_syncing = state["is_syncing"]
        last_err = state["last_error"]
        last_upd = to_madrid(state["last_updated"])
        sync_msg = state.get("sync_msg", "Sincronizando en segundo plano...")
        sync_pct = state.get("sync_pct", 0)

    if st.session_state.get("was_syncing") and not is_syncing:
        st.session_state["was_syncing"] = False
        if not last_err:
            st.session_state["sync_just_done"] = True
        st.rerun()

    if is_syncing:
        dot_cls = "dot-sync"
        status_text = f"Sincronizando ({sync_pct}%) · {sync_msg}"
    elif last_err:
        dot_cls = "dot-err"
        status_text = "Error en la última sincronización"
    elif last_upd:
        dot_cls = "dot-ok"
        status_text = f"Actualizado: {last_upd.strftime('%d/%m/%Y %H:%M')} (Madrid)"
    else:
        dot_cls = "dot-sync"
        status_text = "Sin datos"

    allowed_clinics = current_user.get("allowed_clinics", ["*"])
    scope_txt = "" if "*" in allowed_clinics else f" · {', '.join(allowed_clinics)}"
    user_badge_html = (
        f'<div class="user-pill">Usuario: {current_user.get("name", "")}{scope_txt}</div>'
        if auth_enabled else ""
    )

    if auth_enabled:
        h_left, h_btn1, h_btn2 = st.columns([5.2, 1.1, 0.9], vertical_alignment="center")
    else:
        h_left, h_btn1 = st.columns([5.8, 1.2], vertical_alignment="center")
        h_btn2 = None

    with h_left:
        st.markdown(
            f'<div class="exec-header">'
            f'<div>'
            f'<div class="exec-title">Cuadro de Mando Clínicas · {year_span}</div>'
            f'<div class="exec-subtitle">Análisis de Facturación, Primeras Visitas y Captación · Autor: Hao Li</div>'
            f'</div>'
            f'<div class="header-right-info">'
            f'{user_badge_html}'
            f'<div class="status-badge" title="{status_text}"><span class="dot {dot_cls}"></span><span>{status_text}</span></div>'
            f'</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

    with h_btn1:
        if st.button("Actualizar datos", use_container_width=True, disabled=is_syncing):
            res_flag = trigger_background_sync(force=True)
            if res_flag.startswith("cooldown:"):
                st.toast(f"Datos recientes. Espera {res_flag.split(':')[1]} s antes de actualizar de nuevo.")
            elif res_flag == "started":
                st.session_state["was_syncing"] = True
                st.toast("Actualización incremental iniciada en segundo plano.")
                st.rerun()

    if h_btn2 is not None:
        with h_btn2:
            if st.button("Cerrar sesión", use_container_width=True):
                st.session_state.pop("authenticated", None)
                st.session_state.pop("user", None)
                st.rerun()


render_header_bar()

if st.session_state.pop("sync_just_done", False):
    st.toast("Datos actualizados correctamente.")

if state["last_error"]:
    if is_full_access():
        st.warning(f"Detalle del error de sincronización: {state['last_error']}")
    else:
        st.warning("No se pudo completar la sincronización. Contacta con el administrador.")

# 按当前登录用户的 allowed_clinics 实时隔离数据
ds = scope_data_by_clinics(state["data"], current_user.get("allowed_clinics", ["*"]))
visible_clinics = sorted(ds["ingresos_calendario"]["clinic_name"].unique()) if not ds["ingresos_calendario"].empty else ["CENTRAL", "LUCERO", "LEYVA"]


# ============================================================================
# 主导航模块（8 大视图，含全新 LTV & Flujo）
# ============================================================================
tabs = st.tabs([
    "Anual",
    "Mensual",
    "Calendario Facturación",
    "Calendario Primera Visita",
    "Comparativa de Periodos",
    "Referidores y Campañas",
    "Frecuencia Horaria",
    "LTV, Retención y Flujo",
])


# -------------------- 1. Anual (含精确同日同比 + MTD/YTD仪表盘 + Excel导出) --------------------
with tabs[0]:
    ing_cal = ds["ingresos_calendario"]
    pv_cal = ds["primera_calendario"]

    cur_ytd_fact = float(filter_by_date(ing_cal, "effective_date", ytd_start, today)["Facturado"].sum())
    prev_ytd_fact = float(filter_by_date(ing_cal, "effective_date", prev_start, prev_end)["Facturado"].sum())
    cur_mtd_fact = float(filter_by_date(ing_cal, "effective_date", mtd_start, today)["Facturado"].sum())
    prev_mtd_fact = float(filter_by_date(ing_cal, "effective_date", prev_mtd_start, prev_end)["Facturado"].sum())

    cur_ytd_pv = int(filter_by_date(pv_cal, "created_at", ytd_start, today)["n"].sum())
    prev_ytd_pv = int(filter_by_date(pv_cal, "created_at", prev_start, prev_end)["n"].sum())
    cur_mtd_pv = int(filter_by_date(pv_cal, "created_at", mtd_start, today)["n"].sum())
    prev_mtd_pv = int(filter_by_date(pv_cal, "created_at", prev_mtd_start, prev_end)["n"].sum())

    if prev_ytd_fact > 0:
        pct_ytd_f = (cur_ytd_fact - prev_ytd_fact) / prev_ytd_fact * 100
        delta_ytd_f = f"{fmt_es_pct(pct_ytd_f)} vs mismo periodo {cur_year - 1}"
        tone_f = "pos" if pct_ytd_f >= 0 else "neg"
        pace_ytd_f = cur_ytd_fact / prev_ytd_fact * 100
    else:
        delta_ytd_f, tone_f, pace_ytd_f = "Sin comparativa previa", "neu", 0.0

    if prev_ytd_pv > 0:
        pct_ytd_p = (cur_ytd_pv - prev_ytd_pv) / prev_ytd_pv * 100
        delta_ytd_p = f"{fmt_es_pct(pct_ytd_p)} vs mismo periodo {cur_year - 1}"
        tone_p = "pos" if pct_ytd_p >= 0 else "neg"
        pace_ytd_p = cur_ytd_pv / prev_ytd_pv * 100
    else:
        delta_ytd_p, tone_p, pace_ytd_p = "Sin comparativa previa", "neu", 0.0

    pace_mtd_f = (cur_mtd_fact / prev_mtd_fact * 100) if prev_mtd_fact > 0 else 0.0
    pace_mtd_p = (cur_mtd_pv / prev_mtd_pv * 100) if prev_mtd_pv > 0 else 0.0

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        if has_perm("anual_fact"):
            render_kpi_card(f"Facturación YTD {cur_year}", f"{fmt_es_int(cur_ytd_fact)} €", delta_ytd_f, tone_f)
        else:
            render_kpi_card(f"Facturación YTD {cur_year}", "Restringido", "Sin autorización", "neu")
    with k2:
        if has_perm("anual_pv"):
            render_kpi_card(f"Primeras Visitas YTD {cur_year}", fmt_es_int(cur_ytd_pv), delta_ytd_p, tone_p)
        else:
            render_kpi_card(f"Primeras Visitas YTD {cur_year}", "Restringido", "Sin autorización", "neu")
    with k3:
        if has_perm("anual_fact"):
            mtd_delta_f = f"{fmt_es_pct((cur_mtd_fact - prev_mtd_fact) / prev_mtd_fact * 100)} vs mes {cur_year - 1}" if prev_mtd_fact > 0 else "Mes en curso"
            mtd_tone_f = "pos" if (prev_mtd_fact > 0 and cur_mtd_fact >= prev_mtd_fact) else ("neg" if prev_mtd_fact > 0 else "neu")
            render_kpi_card(f"Facturación Mes Actual ({MONTHS_ES[today.month - 1]})", f"{fmt_es_int(cur_mtd_fact)} €", mtd_delta_f, mtd_tone_f)
        else:
            render_kpi_card("Facturación Mes Actual", "Restringido", "Sin autorización", "neu")
    with k4:
        if has_perm("anual_pv"):
            mtd_delta_p = f"{fmt_es_pct((cur_mtd_pv - prev_mtd_pv) / prev_mtd_pv * 100)} vs mes {cur_year - 1}" if prev_mtd_pv > 0 else "Mes en curso"
            mtd_tone_p = "pos" if (prev_mtd_pv > 0 and cur_mtd_pv >= prev_mtd_pv) else ("neg" if prev_mtd_pv > 0 else "neu")
            render_kpi_card(f"Primeras Mes Actual ({MONTHS_ES[today.month - 1]})", fmt_es_int(cur_mtd_pv), mtd_delta_p, mtd_tone_p)
        else:
            render_kpi_card("Primeras Mes Actual", "Restringido", "Sin autorización", "neu")

    st.markdown("<div style='height: 14px;'></div>", unsafe_allow_html=True)

    # 同日同比达成率仪表盘 (100% = 与去年同期持平)
    g1, g2, g3, g4 = st.columns(4)
    with g1:
        with st.container(border=True):
            if has_perm("anual_fact"):
                render_pace_gauge(pace_ytd_f, "Ritmo Facturación YTD", f"100% = {fmt_es_int(prev_ytd_fact)} €", "g_ytd_f")
            else:
                render_locked_card("Ritmo Facturación YTD")
    with g2:
        with st.container(border=True):
            if has_perm("anual_fact"):
                render_pace_gauge(pace_mtd_f, f"Ritmo Facturación {MONTHS_ES[today.month - 1]}", f"100% = {fmt_es_int(prev_mtd_fact)} €", "g_mtd_f")
            else:
                render_locked_card("Ritmo Facturación Mes")
    with g3:
        with st.container(border=True):
            if has_perm("anual_pv"):
                render_pace_gauge(pace_ytd_p, "Ritmo Primeras YTD", f"100% = {fmt_es_int(prev_ytd_pv)} visitas", "g_ytd_p")
            else:
                render_locked_card("Ritmo Primeras YTD")
    with g4:
        with st.container(border=True):
            if has_perm("anual_pv"):
                render_pace_gauge(pace_mtd_p, f"Ritmo Primeras {MONTHS_ES[today.month - 1]}", f"100% = {fmt_es_int(prev_mtd_pv)} visitas", "g_mtd_p")
            else:
                render_locked_card("Ritmo Primeras Mes")

    # 一键导出 Excel 财务与运营汇总表
    if has_perm("anual_fact") and (is_full_access() or has_perm("export_excel")):
        _, exp_col = st.columns([5.2, 1.8])
        with exp_col:
            xlsx_bytes = build_excel_bytes({
                "Anual_Facturacion": ds["ingresos_anual_total"],
                "Anual_Primeras": ds["primera_anual_total"],
                "Fact_Por_Clinica": ds["ingresos_anual_clinica"],
                "PV_Por_Clinica": ds["primera_anual_clinica"],
                "Mensual_Facturacion": ds["ingresos_m_total"],
                "Mensual_Primeras": ds["primera_m_total"],
                "Cohortes_LTV": ds["cohort_agg"],
            })
            st.download_button(
                label="Descargar resumen Excel (.xlsx)",
                data=xlsx_bytes,
                file_name=f"Informe_Clinicas_{today.strftime('%Y%m%d')}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
            )

    fact_df = ds["ingresos_anual_total"]
    pv_df = ds["primera_anual_total"]
    c1, c2 = st.columns(2)
    with c1:
        with st.container(border=True):
            if has_perm("anual_fact"):
                render_annual_bar(fact_df, "Año", "Facturado (€)", "Facturado Total Anual", "Facturado", "anual_fact_tot", is_euro=True)
            else:
                render_locked_card("Facturado Total Anual")
        with st.container(border=True):
            if has_perm("anual_pv"):
                render_annual_bar(pv_df, "Año", "Primeras visitas", "Primera Visita Total por Año", "n", "anual_pv_tot", is_euro=False)
            else:
                render_locked_card("Primera Visita Total por Año")
    with c2:
        with st.container(border=True):
            if has_perm("anual_fact"):
                render_annual_bar_clinic(ds["ingresos_anual_clinica"], "Año", "Facturado (€)", "Facturado Anual por Clínica", "Facturado", "anual_fact_cli", is_euro=True)
            else:
                render_locked_card("Facturado Anual por Clínica")
        with st.container(border=True):
            if has_perm("anual_pv"):
                render_annual_bar_clinic(ds["primera_anual_clinica"], "Año", "Primeras visitas", "Primera Visita Anual por Clínica", "n", "anual_pv_cli", is_euro=False)
            else:
                render_locked_card("Primera Visita Anual por Clínica")


# -------------------- 2. Mensual --------------------
with tabs[1]:
    m_tabs = st.tabs(["Facturación", "Facturación de Primeras", "Primera Visita"])
    with m_tabs[0]:
        if has_perm("mensual_fact"):
            with st.container(border=True):
                render_monthly_lines_multi(ds["ingresos_m_total"], "Facturado Total por Mes", "Facturado (€)", True, "m_fact_tot")
            with st.container(border=True):
                render_monthly_lines_by_clinic(ds["ingresos_m_clinica"], "Facturado Mensual por Clínica", "Facturado (€)", True, "m_fact_cli")
        else:
            with st.container(border=True):
                render_locked_card("Facturación Mensual")
    with m_tabs[1]:
        if has_perm("mensual_fact_pv"):
            with st.container(border=True):
                render_monthly_lines_multi(ds["primera_fact_m_total"], "Facturado Total de Primeras por Mes", "Facturado (€)", True, "m_pf_tot")
            with st.container(border=True):
                render_monthly_lines_by_clinic(ds["primera_fact_m_clinica"], "Facturado de Primeras Mensual por Clínica", "Facturado (€)", True, "m_pf_cli")
        else:
            with st.container(border=True):
                render_locked_card("Facturación Mensual de Primeras")
    with m_tabs[2]:
        if has_perm("mensual_pv"):
            with st.container(border=True):
                render_monthly_lines_multi(ds["primera_m_total"], "Primera Visita Total por Mes", "Primeras visitas", False, "m_pv_tot")
            with st.container(border=True):
                render_monthly_lines_by_clinic(ds["primera_m_clinica"], "Primera Visita Mensual por Clínica", "Primeras visitas", False, "m_pv_cli")
        else:
            with st.container(border=True):
                render_locked_card("Primera Visita Mensual")


# -------------------- 3. Calendario Facturación --------------------
with tabs[2]:
    if has_perm("cal_fact"):
        fc_tabs = st.tabs([c.title() for c in visible_clinics])
        for tab, clinic in zip(fc_tabs, visible_clinics):
            with tab:
                with st.container(border=True):
                    sub = ds["ingresos_calendario"]
                    render_calendar_heat(sub[sub["clinic_name"] == clinic], "effective_date", "Facturado", f"{clinic} · Facturado (€)", f"cal_f_{clinic}", is_euro=True)
    else:
        with st.container(border=True):
            render_locked_card("Calendario Diario de Facturación")


# -------------------- 4. Calendario Primera Visita --------------------
with tabs[3]:
    if has_perm("cal_pv"):
        pc_tabs = st.tabs([c.title() for c in visible_clinics])
        for tab, clinic in zip(pc_tabs, visible_clinics):
            with tab:
                with st.container(border=True):
                    sub = ds["primera_calendario"]
                    render_calendar_heat(sub[sub["clinic_name"] == clinic], "created_at", "n", f"{clinic} · Primera Visita", f"cal_pv_{clinic}", is_euro=False)
    else:
        with st.container(border=True):
            render_locked_card("Calendario Diario de Primera Visita")


# -------------------- 5. Comparativa de Periodos --------------------
def compare_sum_df(df: pd.DataFrame, date_col: str, val_col: str, r1: tuple, r2: tuple) -> pd.DataFrame:
    d1 = filter_by_date(df, date_col, r1[0], r1[1]).groupby("clinic_name", as_index=False)[val_col].sum().rename(columns={val_col: "Periodo1"})
    d2 = filter_by_date(df, date_col, r2[0], r2[1]).groupby("clinic_name", as_index=False)[val_col].sum().rename(columns={val_col: "Periodo2"})
    m = pd.merge(d1, d2, on="clinic_name", how="outer").fillna(0)
    return m.sort_values("clinic_name")


with tabs[4]:
    ps_tabs = st.tabs(["Primera Visita", "Facturación", "Primeras por Referidor Externo", "Facturación por Referidor Externo"])

    with ps_tabs[0]:
        if has_perm("cmp_pv"):
            with st.container(border=True):
                st.markdown('<div class="section-caption">Parámetros de Comparativa</div>', unsafe_allow_html=True)
                f1, f2 = st.columns(2)
                with f1:
                    r1 = st.date_input("Periodo 1:", value=(prev_start, prev_end), key="pv_r1")
                with f2:
                    r2 = st.date_input("Periodo 2:", value=(ytd_start, today), key="pv_r2")
            if len(r1) == 2 and len(r2) == 2:
                res = compare_sum_df(ds["primera_calendario"], "created_at", "n", r1, r2)
                c1, c2 = st.columns(2)
                with c1:
                    with st.container(border=True):
                        render_period_compare_bar(["Total Clínicas"], [res["Periodo1"].sum()], [res["Periodo2"].sum()],
                                                  "Comparación Total de Primeras Visitas", "Primeras Visitas", False, "cmp_pv_tot")
                with c2:
                    with st.container(border=True):
                        render_period_compare_bar(res["clinic_name"].tolist(), res["Periodo1"].tolist(), res["Periodo2"].tolist(),
                                                  "Comparación de Primeras Visitas por Clínica", "Primeras Visitas", False, "cmp_pv_cli")
        else:
            with st.container(border=True):
                render_locked_card("Comparativa de Primera Visita")

    with ps_tabs[1]:
        if has_perm("cmp_fact"):
            with st.container(border=True):
                st.markdown('<div class="section-caption">Parámetros de Comparativa</div>', unsafe_allow_html=True)
                f1, f2 = st.columns(2)
                with f1:
                    r3 = st.date_input("Periodo 1:", value=(prev_start, prev_end), key="f_r1")
                with f2:
                    r4 = st.date_input("Periodo 2:", value=(ytd_start, today), key="f_r2")
            if len(r3) == 2 and len(r4) == 2:
                res = compare_sum_df(ds["ingresos_calendario"], "effective_date", "Facturado", r3, r4)
                if is_full_access() or has_perm("export_excel"):
                    res_export = res.copy()
                    res_export["Diferencia"] = res_export["Periodo2"] - res_export["Periodo1"]
                    st.download_button(
                        label="Exportar comparativa a Excel (.xlsx)",
                        data=build_excel_bytes({"Comparativa_Facturacion": res_export}),
                        file_name=f"Comparativa_Facturacion_{today.strftime('%Y%m%d')}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                c1, c2 = st.columns(2)
                with c1:
                    with st.container(border=True):
                        render_period_compare_bar(["Total Clínicas"], [res["Periodo1"].sum()], [res["Periodo2"].sum()],
                                                  "Comparación Total de Facturación", "Importe (€)", True, "cmp_f_tot")
                with c2:
                    with st.container(border=True):
                        render_period_compare_bar(res["clinic_name"].tolist(), res["Periodo1"].tolist(), res["Periodo2"].tolist(),
                                                  "Comparación de Facturación por Clínica", "Importe (€)", True, "cmp_f_cli")
        else:
            with st.container(border=True):
                render_locked_card("Comparativa de Facturación")

    with ps_tabs[2]:
        if has_perm("cmp_pv_ref"):
            with st.container(border=True):
                st.markdown('<div class="section-caption">Parámetros de Comparativa</div>', unsafe_allow_html=True)
                f1, f2 = st.columns(2)
                with f1:
                    pr1 = st.date_input("Periodo 1:", value=(prev_start, prev_end), key="pvref_r1")
                with f2:
                    pr2 = st.date_input("Periodo 2:", value=(ytd_start, today), key="pvref_r2")
            if len(pr1) == 2 and len(pr2) == 2:
                df_ref = ds["pacientes_referidor"]
                d1 = filter_by_date(df_ref, "date", pr1[0], pr1[1])[["clinic_name", "referidor", "n"]].rename(columns={"n": "valor"})
                d1["periodo"] = 1
                d2 = filter_by_date(df_ref, "date", pr2[0], pr2[1])[["clinic_name", "referidor", "n"]].rename(columns={"n": "valor"})
                d2["periodo"] = 2
                comb = pd.concat([d1, d2], ignore_index=True)
                c1, c2 = st.columns(2)
                with c1:
                    with st.container(border=True):
                        render_stacked_total(comb, "Primeras por Referidor Externo", "Primeras visitas", False, "stk_pv_tot")
                with c2:
                    with st.container(border=True):
                        render_stacked_clinic_timeline(comb, "Primeras por Referidor Externo y Clínica", "Primeras visitas", False, "stk_pv_cli")
        else:
            with st.container(border=True):
                render_locked_card("Comparativa de Primeras por Referidor Externo")

    with ps_tabs[3]:
        if has_perm("cmp_fact_ref"):
            with st.container(border=True):
                st.markdown('<div class="section-caption">Parámetros de Comparativa</div>', unsafe_allow_html=True)
                f1, f2 = st.columns(2)
                with f1:
                    fr1 = st.date_input("Periodo 1:", value=(prev_start, prev_end), key="fref_r1")
                with f2:
                    fr2 = st.date_input("Periodo 2:", value=(ytd_start, today), key="fref_r2")
            if len(fr1) == 2 and len(fr2) == 2:
                df_fref = ds["facturacion_referidor"]
                d1 = filter_by_date(df_fref, "date", fr1[0], fr1[1])[["clinic_name", "referidor", "amount"]].rename(columns={"amount": "valor"})
                d1["periodo"] = 1
                d2 = filter_by_date(df_fref, "date", fr2[0], fr2[1])[["clinic_name", "referidor", "amount"]].rename(columns={"amount": "valor"})
                d2["periodo"] = 2
                comb = pd.concat([d1, d2], ignore_index=True)
                c1, c2 = st.columns(2)
                with c1:
                    with st.container(border=True):
                        render_stacked_total(comb, "Facturación por Referidor Externo", "Importe (€)", True, "stk_f_tot")
                with c2:
                    with st.container(border=True):
                        render_stacked_clinic_timeline(comb, "Facturación por Referidor Externo y Clínica", "Importe (€)", True, "stk_f_cli")
        else:
            with st.container(border=True):
                render_locked_card("Comparativa de Facturación por Referidor Externo")


# -------------------- 6. Referidores y Campañas --------------------
with tabs[5]:
    rc_tabs = st.tabs(["Ref. Externo (Primeras Visitas)", "Primera Visita (Campaña)", "Facturación (Tipo Paciente)"])

    with rc_tabs[0]:
        if has_perm("ref_pv"):
            with st.container(border=True):
                f1, _ = st.columns([1, 2])
                with f1:
                    st.markdown('<div class="section-caption">Filtro de Periodo</div>', unsafe_allow_html=True)
                    dr5 = st.date_input("Seleccionar Periodo:", value=(ytd_start, today), key="ref_r5")
            if len(dr5) == 2:
                sub = filter_by_date(ds["pacientes_referidor"], "date", dr5[0], dr5[1])
                c1, c2 = st.columns(2)
                with c1:
                    with st.container(border=True):
                        tot = sub.groupby("referidor", as_index=False)["n"].sum()
                        render_pie(tot, "referidor", "n", "Primeras Visitas por Referidor Externo", "pie_ref_tot", radius=["36%", "58%"], mode="int")
                with c2:
                    with st.container(border=True):
                        cli = sub.groupby(["clinic_name", "referidor"], as_index=False)["n"].sum()
                        render_pie_timeline(cli, "clinic_name", "referidor", "n", "Primeras Visitas por Referidor Externo y Clínica", "pie_ref_cli", radius=["34%", "54%"], mode="int")
        else:
            with st.container(border=True):
                render_locked_card("Primeras Visitas por Referidor Externo")

    with rc_tabs[1]:
        if has_perm("campanas"):
            c1, c2 = st.columns(2)
            with c1:
                with st.container(border=True):
                    render_campaign_chart(ds["eficiente_campana_ano"], "Campañas (FACEBOOK ADS, INTERNET, TIKTOK) - Total", "camp_tot")
                if "LUCERO" in visible_clinics:
                    with st.container(border=True):
                        sub_lu = ds["eficiente_campana_ano_clinica"]
                        render_campaign_chart(sub_lu[sub_lu["name"] == "LUCERO"], "Campañas (FACEBOOK ADS, INTERNET, TIKTOK) - LUCERO", "camp_luc")
            with c2:
                sub_ce = ds["eficiente_campana_ano_clinica"]
                if "CENTRAL" in visible_clinics:
                    with st.container(border=True):
                        render_campaign_chart(sub_ce[sub_ce["name"] == "CENTRAL"], "Campañas (FACEBOOK ADS, INTERNET, TIKTOK) - CENTRAL", "camp_cen")
                if "LEYVA" in visible_clinics:
                    with st.container(border=True):
                        render_campaign_chart(sub_ce[sub_ce["name"] == "LEYVA"], "Campañas (FACEBOOK ADS, INTERNET, TIKTOK) - LEYVA", "camp_ley")
        else:
            with st.container(border=True):
                render_locked_card("Rendimiento de Campañas")

    with rc_tabs[2]:
        if has_perm("ref_fact_tipo"):
            with st.container(border=True):
                f1, _ = st.columns([1, 2])
                with f1:
                    st.markdown('<div class="section-caption">Filtro de Periodo</div>', unsafe_allow_html=True)
                    dr6 = st.date_input("Seleccionar Periodo:", value=(ytd_start, today), key="ref_r6")
            if len(dr6) == 2:
                sub = filter_by_date(ds["facturacion_tipo_paciente"], "effective_date", dr6[0], dr6[1])
                c1, c2 = st.columns(2)
                with c1:
                    with st.container(border=True):
                        tot_amt = sub.groupby("patient_referrer.first_name", as_index=False)["amount"].sum()
                        tot_amt["amount"] = tot_amt["amount"].round(2)
                        render_pie(tot_amt, "patient_referrer.first_name", "amount", "Facturación por Tipo de Pacientes",
                                   "pie_tp_amt", radius=["36%", "58%"], mode="euro")
                with c2:
                    with st.container(border=True):
                        tot_cnt = sub.groupby("patient_referrer.first_name", as_index=False)["patient_id"].nunique().rename(columns={"patient_id": "patients"})
                        render_pie(tot_cnt, "patient_referrer.first_name", "patients", "Nº Pacientes Pagados por Tipo de Pacientes",
                                   "pie_tp_cnt", radius=["36%", "58%"], mode="int")
        else:
            with st.container(border=True):
                render_locked_card("Facturación por Tipo de Paciente")


# -------------------- 7. Frecuencia Horaria (新增 星期×小时热力矩阵) --------------------
with tabs[6]:
    if has_perm("frecuencia"):
        fq_tabs = st.tabs(["Matriz Día × Hora", "Días de Semana", "Horas", "Días de Semana y Horas"])
        with fq_tabs[0]:
            with st.container(border=True):
                render_weekday_hour_heatmap(ds["weekday_horas"], "Mapa de Calor Semanal · Día vs Hora", "fq_heatmap")
        with fq_tabs[1]:
            c1, c2 = st.columns(2)
            with c1:
                with st.container(border=True):
                    render_pie(ds["weekday"], "weekdays", "Primeras", "Primeras por Días de Semana (2020 - Actual)",
                               "fq_wd", rose=True, radius=["16%", "58%"], mode="rose")
            with c2:
                with st.container(border=True):
                    render_pie_timeline(ds["weekday_clinic"], "name", "weekdays", "Primeras", "Primeras por Clínica y Días de Semana (2020 - Actual)",
                                        "fq_wd_c", rose=True, radius=["16%", "54%"], mode="rose")
        with fq_tabs[2]:
            c1, c2 = st.columns(2)
            with c1:
                with st.container(border=True):
                    render_simple_bar(ds["horas"], "hour", "Primeras", "Primeras por Horas (2020 - Actual)", "fq_hr")
            with c2:
                with st.container(border=True):
                    render_bar_timeline(ds["horas_clinic"], "name", "hour", "Primeras", "Primeras por Clínica y Horas (2020 - Actual)", "fq_hr_c")
        with fq_tabs[3]:
            with st.container(border=True):
                render_bar_timeline(ds["weekday_horas"], "weekday", "hour", "Primeras",
                                    "Primeras por Días de Semana y Horas (2020 - Actual)", "fq_wd_hr", groups_order=DIAS_ES)
            with st.container(border=True):
                whc = ds["weekday_horas_c"]
                clinic_cols = [c for c in whc.columns if c not in ("weekday", "hour")]
                render_grouped_bar_timeline(whc, "weekday", "hour", clinic_cols,
                                            "Primeras por Días, Horas y Clínicas (2020 - Actual)", "fq_wd_hr_c", groups_order=DIAS_ES)
    else:
        with st.container(border=True):
            render_locked_card("Frecuencia Horaria de Primeras Visitas")


# -------------------- 8. 全新：LTV, Retención y Flujo --------------------
with tabs[7]:
    adv_tabs = st.tabs([
        "Nuevos vs Recurrentes",
        "Cohortes LTV y Conversión",
        "Calidad por Canal (Burbuja)",
        "Flujo de Captación (Sankey)",
    ])

    with adv_tabs[0]:
        if has_perm("ltv_cohortes"):
            with st.container(border=True):
                render_new_vs_returning(ds["new_vs_ret_daily"], "Composición de Facturación · Pacientes Nuevos vs Recurrentes", "adv_nvr")
        else:
            with st.container(border=True):
                render_locked_card("Ingresos Nuevos vs Recurrentes")

    with adv_tabs[1]:
        if has_perm("ltv_cohortes"):
            c1, c2 = st.columns(2)
            with c1:
                with st.container(border=True):
                    render_cohort_ltv_heatmap(ds["cohort_agg"], "Matriz de Cohortes · LTV Acumulado por Paciente", "adv_coh_ltv")
            with c2:
                with st.container(border=True):
                    render_cohort_conversion(ds["cohort_agg"], "Tasa de Conversión a Pago y Ticket Medio por Cohorte", "adv_coh_conv")
        else:
            with st.container(border=True):
                render_locked_card("Cohortes LTV y Conversión")

    with adv_tabs[2]:
        if has_perm("calidad_canal"):
            with st.container(border=True):
                f1, _ = st.columns([1, 2])
                with f1:
                    st.markdown('<div class="section-caption">Periodo de Análisis</div>', unsafe_allow_html=True)
                    bub_range = st.date_input("Seleccionar Periodo:", value=(prev_start, today), key="bub_r")
            if len(bub_range) == 2:
                sub_b = filter_by_date(ds["captacion_calidad"], "date", bub_range[0], bub_range[1])
                with st.container(border=True):
                    render_channel_bubble(sub_b, "Matriz Volumen vs Calidad por Canal de Captación", "adv_bubble")
        else:
            with st.container(border=True):
                render_locked_card("Calidad por Canal (Burbuja)")

    with adv_tabs[3]:
        if has_perm("sankey"):
            with st.container(border=True):
                st.markdown('<div class="section-caption">Parámetros del Flujo Sankey</div>', unsafe_allow_html=True)
                f1, f2 = st.columns([1.4, 1])
                with f1:
                    sk_range = st.date_input("Seleccionar Periodo:", value=(ytd_start, today), key="sk_r")
                with f2:
                    sk_metric_lbl = st.radio("Métrica del Flujo:", ["Nº Pacientes", "Facturación (€)"], horizontal=True, key="sk_m")
            if len(sk_range) == 2:
                sub_s = filter_by_date(ds["captacion_calidad"], "date", sk_range[0], sk_range[1])
                metric_col = "n_patients" if sk_metric_lbl == "Nº Pacientes" else "amount_total"
                with st.container(border=True):
                    render_sankey(sub_s, metric_col, f"Flujo de Captación y Conversión ({sk_metric_lbl})", f"adv_sankey_{metric_col}")import hmac
import io
import json
import threading
from datetime import date, datetime
import pandas as pd
import streamlit as st

from data_pipeline import (
    CACHE_TTL_HOURS,
    DIAS_ES,
    FORCE_COOLDOWN_SEC,
    MONTHS_ES,
    fetch_and_prepare_data,
    get_api_headers,
    get_secret,
    get_supabase_cfg,
    load_dashboard_cache,
    now_madrid,
    scope_data_by_clinics,
    to_madrid,
    today_madrid,
)
from charts import (
    render_annual_bar,
    render_annual_bar_clinic,
    render_bar_timeline,
    render_calendar_heat,
    render_campaign_chart,
    render_channel_bubble,
    render_cohort_conversion,
    render_cohort_ltv_heatmap,
    render_grouped_bar_timeline,
    render_monthly_lines_by_clinic,
    render_monthly_lines_multi,
    render_new_vs_returning,
    render_pace_gauge,
    render_period_compare_bar,
    render_pie,
    render_pie_timeline,
    render_sankey,
    render_simple_bar,
    render_stacked_clinic_timeline,
    render_stacked_total,
    render_weekday_hour_heatmap,
)
import stripe_panel

today = today_madrid()
cur_year = today.year
year_span = f"2018-{cur_year}"
ytd_start = date(cur_year, 1, 1)
mtd_start = date(cur_year, today.month, 1)
prev_start = date(cur_year - 1, 1, 1)
prev_mtd_start = date(cur_year - 1, today.month, 1)
try:
    prev_end = today.replace(year=cur_year - 1)
except ValueError:
    prev_end = today.replace(year=cur_year - 1, day=28)

st.set_page_config(
    page_title=f"Cuadro de Mando · Salud Dental Blanco | {year_span}",
    page_icon=None,
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

html, body, [class*="css"] {
  font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
}

.stApp {
  background-color: #F1F5F9;
  color: #0F172A;
}

#MainMenu, footer, .stDeployButton, [data-testid="stDecoration"] {
  display: none !important;
}
[data-testid="stHeader"] {
  background: transparent;
  height: 0.5rem;
}
.block-container {
  padding-top: 1.25rem !important;
  padding-bottom: 2rem !important;
  max-width: 1500px;
}

.exec-header {
  background-color: #1B4965;
  color: #FFFFFF;
  border-radius: 10px;
  padding: 16px 24px;
  margin-bottom: 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  box-shadow: 0 2px 6px rgba(15, 23, 42, 0.08);
}
.exec-title {
  font-size: 1.22rem;
  font-weight: 700;
  letter-spacing: -0.015em;
  margin: 0;
  color: #FFFFFF;
}
.exec-subtitle {
  font-size: 0.78rem;
  color: rgba(255, 255, 255, 0.80);
  margin-top: 3px;
}

.header-right-info {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.user-pill {
  background: rgba(255, 255, 255, 0.08);
  border: 1px solid rgba(255, 255, 255, 0.16);
  padding: 6px 12px;
  border-radius: 999px;
  font-size: 0.76rem;
  font-weight: 500;
  color: #E2E8F0;
}

.status-badge {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  background: rgba(255, 255, 255, 0.12);
  border: 1px solid rgba(255, 255, 255, 0.18);
  padding: 6px 12px;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 500;
  color: #F8FAFC;
  max-width: 440px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  display: inline-block;
  flex-shrink: 0;
}
.dot-ok { background-color: #34D399; }
.dot-sync { background-color: #FBBF24; }
.dot-err { background-color: #F87171; }

[data-testid="stVerticalBlockBorderWrapper"] {
  background-color: #FFFFFF;
  border: 1px solid #E2E8F0 !important;
  border-radius: 10px !important;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
  padding: 1rem 1.25rem !important;
}

.kpi-card {
  background-color: #FFFFFF;
  border: 1px solid #E2E8F0;
  border-radius: 10px;
  padding: 18px 20px;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
  height: 100%;
}
.kpi-label {
  font-size: 0.74rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: #64748B;
  margin-bottom: 8px;
}
.kpi-value {
  font-size: 1.65rem;
  font-weight: 700;
  color: #0F172A;
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
  margin-bottom: 10px;
}
.kpi-delta {
  display: inline-block;
  font-size: 0.75rem;
  font-weight: 600;
  padding: 3px 9px;
  border-radius: 6px;
  font-variant-numeric: tabular-nums;
}
.delta-pos { background-color: #ECFDF5; color: #047857; }
.delta-neg { background-color: #FEF2F2; color: #B91C1C; }
.delta-neu { background-color: #F1F5F9; color: #475569; }

.locked-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  background-color: #F8FAFC;
  border: 1px dashed #CBD5E1;
  border-radius: 8px;
  padding: 48px 24px;
  min-height: 220px;
}
.locked-title {
  font-size: 0.95rem;
  font-weight: 600;
  color: #334155;
  margin-bottom: 6px;
}
.locked-desc {
  font-size: 0.82rem;
  color: #64748B;
  max-width: 360px;
}

[data-baseweb="tab-list"] {
  gap: 1.4rem;
  border-bottom: 1px solid #CBD5E1;
  margin-bottom: 1rem;
}
[data-baseweb="tab"] {
  font-size: 0.88rem;
  font-weight: 500;
  color: #64748B;
  padding: 10px 2px !important;
  background-color: transparent !important;
}
[data-baseweb="tab"][aria-selected="true"] {
  color: #1B4965 !important;
  font-weight: 600;
}
[data-baseweb="tab-highlight"] {
  background-color: #1B4965 !important;
  height: 2.5px !important;
}

.stButton > button, .stDownloadButton > button {
  border-radius: 8px;
  font-weight: 500;
  font-size: 0.85rem;
  padding: 0.45rem 1rem;
  transition: all 0.15s ease;
}
.stButton > button[kind="primary"] {
  background-color: #1B4965;
  border-color: #1B4965;
}
.stButton > button[kind="primary"]:hover {
  background-color: #13354A;
  border-color: #13354A;
}

.section-caption {
  font-size: 0.74rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: #64748B;
  margin-bottom: 6px;
}

.app-footer {
  margin-top: 2.5rem;
  padding-top: 1rem;
  border-top: 1px solid #E2E8F0;
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 0.76rem;
  color: #64748B;
}
</style>
""", unsafe_allow_html=True)


def get_auth_users() -> dict:
    try:
        if "auth_users" in st.secrets:
            raw = st.secrets["auth_users"]
            return {str(k): dict(v) for k, v in raw.items()}
    except Exception:
        pass
    raw_json = get_secret("AUTH_USERS_JSON")
    if raw_json:
        try:
            return json.loads(raw_json)
        except Exception:
            pass
    return {}


def check_auth() -> bool:
    users = get_auth_users()
    app_pwd = get_secret("APP_PASSWORD")

    if users:
        if st.session_state.get("authenticated") and st.session_state.get("user"):
            return True

        st.markdown("<div style='height: 9vh;'></div>", unsafe_allow_html=True)
        _, mid, _ = st.columns([1.15, 1, 1.15])
        with mid:
            with st.container(border=True):
                st.markdown("#### Acceso Corporativo")
                st.caption(f"Salud Dental Blanco · {year_span} · Autor: Hao Li")
                uname = st.text_input("Usuario", placeholder="Introduce tu usuario")
                pwd = st.text_input("Contraseña", type="password", placeholder="Introduce tu clave")
                if st.button("Iniciar sesión", type="primary", use_container_width=True):
                    u_clean = uname.strip()
                    if u_clean in users:
                        expected_pwd = str(users[u_clean].get("password", ""))
                        if expected_pwd and hmac.compare_digest(pwd, expected_pwd):
                            u_cfg = users[u_clean]
                            st.session_state["authenticated"] = True
                            st.session_state["user"] = {
                                "username": u_clean,
                                "name": str(u_cfg.get("name", u_clean)),
                                "role": str(u_cfg.get("role", "limited")),
                                "allowed": [str(x) for x in u_cfg.get("allowed", [])],
                                "allowed_clinics": [str(x) for x in u_cfg.get("allowed_clinics", ["*"])],
                            }
                            st.rerun()
                    st.error("Usuario o contraseña incorrectos.")
        return False

    if app_pwd:
        if st.session_state.get("authenticated"):
            if "user" not in st.session_state:
                st.session_state["user"] = {
                    "username": "admin", "name": "Hao Li", "role": "full",
                    "allowed": ["*"], "allowed_clinics": ["*"],
                }
            return True

        st.markdown("<div style='height: 9vh;'></div>", unsafe_allow_html=True)
        _, mid, _ = st.columns([1.15, 1, 1.15])
        with mid:
            with st.container(border=True):
                st.markdown("#### Acceso Corporativo")
                st.caption(f"Salud Dental Blanco · {year_span} · Autor: Hao Li")
                pwd = st.text_input("Contraseña de acceso", type="password", placeholder="Introduce tu clave")
                if st.button("Iniciar sesión", type="primary", use_container_width=True):
                    if hmac.compare_digest(pwd, app_pwd):
                        st.session_state["authenticated"] = True
                        st.session_state["user"] = {
                            "username": "admin", "name": "Hao Li", "role": "full",
                            "allowed": ["*"], "allowed_clinics": ["*"],
                        }
                        st.rerun()
                    else:
                        st.error("Credenciales incorrectas.")
        return False

    st.session_state["user"] = {
        "username": "admin", "name": "Hao Li", "role": "full",
        "allowed": ["*"], "allowed_clinics": ["*"],
    }
    return True


def has_perm(perm_key: str) -> bool:
    u = st.session_state.get("user", {})
    if u.get("role") == "full":
        return True
    allowed = u.get("allowed", [])
    return "*" in allowed or perm_key in allowed


def is_full_access() -> bool:
    return has_perm("*")


def render_locked_card(title: str = ""):
    header_html = f'<div class="locked-title">{title} · Acceso restringido</div>' if title else '<div class="locked-title">Acceso restringido</div>'
    st.markdown(
        f'<div class="locked-card">'
        f'{header_html}'
        f'<div class="locked-desc">Tu usuario no tiene permisos para visualizar este módulo o gráfico. Solicita autorización al administrador.</div>'
        f'</div>',
        unsafe_allow_html=True,
    )


if not check_auth():
    st.stop()


@st.cache_resource
def get_shared_state() -> dict:
    sb_cfg = get_supabase_cfg()
    disk = load_dashboard_cache(sb_cfg=sb_cfg)
    return {
        "data": disk["data"] if disk else None,
        "last_updated": to_madrid(disk["updated_at"]) if disk else None,
        "is_syncing": False,
        "sync_msg": "",
        "sync_pct": 0,
        "last_error": None,
        "lock": threading.Lock(),
    }


def trigger_background_sync(force: bool = False) -> str:
    state = get_shared_state()
    with state["lock"]:
        if state["is_syncing"]:
            return "already_running"

        last_upd = to_madrid(state["last_updated"])
        cur_now = now_madrid()

        if not force and last_upd is not None:
            age_h = (cur_now - last_upd).total_seconds() / 3600.0
            if age_h < CACHE_TTL_HOURS:
                return "fresh"

        if force and last_upd is not None:
            secs = (cur_now - last_upd).total_seconds()
            if secs < FORCE_COOLDOWN_SEC:
                return f"cooldown:{int(FORCE_COOLDOWN_SEC - secs)}"

        try:
            headers = get_api_headers()
            sb_cfg = get_supabase_cfg()
        except Exception as e:
            state["last_error"] = str(e)
            return "config_error"

        state["is_syncing"] = True
        state["sync_msg"] = "Iniciando sincronización..."
        state["sync_pct"] = 5
        state["last_error"] = None

    def _on_progress(msg: str, val: float):
        with state["lock"]:
            state["sync_msg"] = msg
            state["sync_pct"] = max(0, min(100, int(round(val * 100))))

    def _worker():
        try:
            new_data = fetch_and_prepare_data(
                progress_cb=_on_progress,
                headers=headers,
                sb_cfg=sb_cfg,
            )
            with state["lock"]:
                state["data"] = new_data
                state["last_updated"] = now_madrid()
                state["sync_msg"] = "Datos actualizados."
                state["sync_pct"] = 100
        except Exception as e:
            with state["lock"]:
                state["last_error"] = str(e)
        finally:
            with state["lock"]:
                state["is_syncing"] = False

    threading.Thread(target=_worker, daemon=True).start()
    return "started"


def fmt_es_int(val: float) -> str:
    return f"{round(val):,}".replace(",", ".")


def fmt_es_pct(pct: float) -> str:
    return f"{pct:+.1f}%".replace(".", ",")


def render_kpi_card(label: str, value: str, delta_text: str, tone: str = "neu"):
    tone_cls = {"pos": "delta-pos", "neg": "delta-neg"}.get(tone, "delta-neu")
    html = (
        f'<div class="kpi-card">'
        f'<div class="kpi-label">{label}</div>'
        f'<div class="kpi-value">{value}</div>'
        f'<span class="kpi-delta {tone_cls}">{delta_text}</span>'
        f'</div>'
    )
    st.markdown(html, unsafe_allow_html=True)


def filter_by_date(df: pd.DataFrame, date_col: str, start_d: date, end_d: date) -> pd.DataFrame:
    if df is None or df.empty:
        return df
    return df[df[date_col].notna() & (df[date_col] >= start_d) & (df[date_col] <= end_d)]


def build_excel_bytes(sheets: dict[str, pd.DataFrame]) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        for name, df in sheets.items():
            df.to_excel(writer, sheet_name=name[:31], index=False)
    buf.seek(0)
    return buf.getvalue()


if "active_module" not in st.session_state:
    st.session_state["active_module"] = "klinikare"

active_module = st.session_state["active_module"]
auth_enabled = bool(get_auth_users() or get_secret("APP_PASSWORD"))
current_user = st.session_state.get("user", {})
state = get_shared_state()

if active_module == "klinikare" and state["data"] is not None:
    trigger_background_sync(force=False)

if active_module == "klinikare" and state["is_syncing"]:
    st.session_state["was_syncing"] = True

run_interval = 2 if (active_module == "klinikare" and state["is_syncing"]) else None


@st.fragment(run_every=run_interval)
def render_header_bar():
    cur_mod = st.session_state.get("active_module", "klinikare")
    with state["lock"]:
        is_syncing = state["is_syncing"]
        last_err = state["last_error"]
        last_upd = to_madrid(state["last_updated"])
        sync_msg = state.get("sync_msg", "Sincronizando en segundo plano...")
        sync_pct = state.get("sync_pct", 0)

    if cur_mod == "klinikare" and st.session_state.get("was_syncing") and not is_syncing:
        st.session_state["was_syncing"] = False
        if not last_err:
            st.session_state["sync_just_done"] = True
        st.rerun()

    if cur_mod == "stripe":
        dot_cls = "dot-ok"
        status_text = "Módulo Stripe · SDB & PDB"
        subtitle_txt = "Panel de Suscripción · Salud Dental Blanco · Autor: Hao Li"
    elif is_syncing:
        dot_cls = "dot-sync"
        status_text = f"Sincronizando ({sync_pct}%) · {sync_msg}"
        subtitle_txt = "Análisis de Facturación, Primeras Visitas y Captación · Autor: Hao Li"
    elif last_err:
        dot_cls = "dot-err"
        status_text = "Error en la última sincronización"
        subtitle_txt = "Análisis de Facturación, Primeras Visitas y Captación · Autor: Hao Li"
    elif last_upd:
        dot_cls = "dot-ok"
        status_text = f"Actualizado: {last_upd.strftime('%d/%m/%Y %H:%M')} (Madrid)"
        subtitle_txt = "Análisis de Facturación, Primeras Visitas y Captación · Autor: Hao Li"
    else:
        dot_cls = "dot-sync"
        status_text = "Sin datos"
        subtitle_txt = "Análisis de Facturación, Primeras Visitas y Captación · Autor: Hao Li"

    allowed_clinics = current_user.get("allowed_clinics", ["*"])
    scope_txt = "" if "*" in allowed_clinics else f" · {', '.join(allowed_clinics)}"
    user_badge_html = (
        f'<div class="user-pill">Usuario: {current_user.get("name", "")}{scope_txt}</div>'
        if auth_enabled else ""
    )

    show_refresh = (cur_mod == "klinikare")
    if show_refresh and auth_enabled:
        h_left, h_btn1, h_btn2 = st.columns([5.2, 1.1, 0.9], vertical_alignment="center")
    elif show_refresh:
        h_left, h_btn1 = st.columns([5.8, 1.2], vertical_alignment="center")
        h_btn2 = None
    elif auth_enabled:
        h_left, h_btn2 = st.columns([6.1, 0.9], vertical_alignment="center")
        h_btn1 = None
    else:
        h_left = st.container()
        h_btn1 = h_btn2 = None

    with h_left:
        st.markdown(
            f'<div class="exec-header">'
            f'<div>'
            f'<div class="exec-title">Cuadro de Mando · Salud Dental Blanco ({year_span})</div>'
            f'<div class="exec-subtitle">{subtitle_txt}</div>'
            f'</div>'
            f'<div class="header-right-info">'
            f'{user_badge_html}'
            f'<div class="status-badge" title="{status_text}"><span class="dot {dot_cls}"></span><span>{status_text}</span></div>'
            f'</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

    if h_btn1 is not None:
        with h_btn1:
            if st.button("Actualizar datos", use_container_width=True, disabled=is_syncing):
                res_flag = trigger_background_sync(force=True)
                if res_flag.startswith("cooldown:"):
                    st.toast(f"Datos recientes. Espera {res_flag.split(':')[1]} s antes de actualizar de nuevo.")
                elif res_flag == "started":
                    st.session_state["was_syncing"] = True
                    st.toast("Actualización incremental iniciada en segundo plano.")
                    st.rerun()

    if h_btn2 is not None:
        with h_btn2:
            if st.button("Cerrar sesión", use_container_width=True):
                st.session_state.pop("authenticated", None)
                st.session_state.pop("user", None)
                st.rerun()


render_header_bar()

m1, m2, _ = st.columns([1.45, 1.6, 3.95])
with m1:
    if st.button(
        f"Clínicas · Klinikare ({year_span})",
        type="primary" if active_module == "klinikare" else "secondary",
        use_container_width=True,
        key="nav_mod_klinikare",
    ):
        st.session_state["active_module"] = "klinikare"
        st.rerun()
with m2:
    if st.button(
        "Suscripciones · Stripe (SDB & PDB)",
        type="primary" if active_module == "stripe" else "secondary",
        use_container_width=True,
        key="nav_mod_stripe",
    ):
        st.session_state["active_module"] = "stripe"
        st.rerun()

st.markdown("<div style='height: 6px;'></div>", unsafe_allow_html=True)

if active_module == "stripe":
    if has_perm("stripe_panel"):
        stripe_panel.render_stripe_panel()
    else:
        with st.container(border=True):
            render_locked_card("Panel de Suscripción · Stripe (SDB & PDB)")
else:
    if state["data"] is None:
        with st.container(border=True):
            st.markdown("#### Inicialización del Sistema (Klinikare)")
            st.caption("Descargando datos desde Klinikare y construyendo modelo analítico. Las próximas cargas serán instantáneas.")
            prog = st.progress(0.0, text="Conectando con el servidor...")
            try:
                headers = get_api_headers()
                sb_cfg = get_supabase_cfg()
                res = fetch_and_prepare_data(
                    progress_cb=lambda msg, val: prog.progress(min(max(val, 0.0), 1.0), text=msg),
                    headers=headers,
                    sb_cfg=sb_cfg,
                )
                with state["lock"]:
                    state["data"] = res
                    state["last_updated"] = now_madrid()
                st.rerun()
            except Exception as e:
                st.error(f"Error al inicializar datos: {e}")
                st.stop()
            finally:
                prog.empty()

    if st.session_state.pop("sync_just_done", False):
        st.toast("Datos actualizados correctamente.")

    if state["last_error"]:
        if is_full_access():
            st.warning(f"Detalle del error de sincronización: {state['last_error']}")
        else:
            st.warning("No se pudo completar la sincronización. Contacta con el administrador.")

    ds = scope_data_by_clinics(state["data"], current_user.get("allowed_clinics", ["*"]))
    visible_clinics = sorted(ds["ingresos_calendario"]["clinic_name"].unique()) if not ds["ingresos_calendario"].empty else ["CENTRAL", "LUCERO", "LEYVA"]

    tabs = st.tabs([
        "Anual",
        "Mensual",
        "Calendario Facturación",
        "Calendario Primera Visita",
        "Comparativa de Periodos",
        "Referidores y Campañas",
        "Frecuencia Horaria",
        "LTV, Retención y Flujo",
    ])

    # -------------------- 1. Anual --------------------
    with tabs[0]:
        ing_cal = ds["ingresos_calendario"]
        pv_cal = ds["primera_calendario"]

        cur_ytd_fact = float(filter_by_date(ing_cal, "effective_date", ytd_start, today)["Facturado"].sum())
        prev_ytd_fact = float(filter_by_date(ing_cal, "effective_date", prev_start, prev_end)["Facturado"].sum())
        cur_mtd_fact = float(filter_by_date(ing_cal, "effective_date", mtd_start, today)["Facturado"].sum())
        prev_mtd_fact = float(filter_by_date(ing_cal, "effective_date", prev_mtd_start, prev_end)["Facturado"].sum())

        cur_ytd_pv = int(filter_by_date(pv_cal, "created_at", ytd_start, today)["n"].sum())
        prev_ytd_pv = int(filter_by_date(pv_cal, "created_at", prev_start, prev_end)["n"].sum())
        cur_mtd_pv = int(filter_by_date(pv_cal, "created_at", mtd_start, today)["n"].sum())
        prev_mtd_pv = int(filter_by_date(pv_cal, "created_at", prev_mtd_start, prev_end)["n"].sum())

        if prev_ytd_fact > 0:
            pct_ytd_f = (cur_ytd_fact - prev_ytd_fact) / prev_ytd_fact * 100
            delta_ytd_f = f"{fmt_es_pct(pct_ytd_f)} vs mismo periodo {cur_year - 1}"
            tone_f = "pos" if pct_ytd_f >= 0 else "neg"
            pace_ytd_f = cur_ytd_fact / prev_ytd_fact * 100
        else:
            delta_ytd_f, tone_f, pace_ytd_f = "Sin comparativa previa", "neu", 0.0

        if prev_ytd_pv > 0:
            pct_ytd_p = (cur_ytd_pv - prev_ytd_pv) / prev_ytd_pv * 100
            delta_ytd_p = f"{fmt_es_pct(pct_ytd_p)} vs mismo periodo {cur_year - 1}"
            tone_p = "pos" if pct_ytd_p >= 0 else "neg"
            pace_ytd_p = cur_ytd_pv / prev_ytd_pv * 100
        else:
            delta_ytd_p, tone_p, pace_ytd_p = "Sin comparativa previa", "neu", 0.0

        pace_mtd_f = (cur_mtd_fact / prev_mtd_fact * 100) if prev_mtd_fact > 0 else 0.0
        pace_mtd_p = (cur_mtd_pv / prev_mtd_pv * 100) if prev_mtd_pv > 0 else 0.0

        k1, k2, k3, k4 = st.columns(4)
        with k1:
            if has_perm("anual_fact"):
                render_kpi_card(f"Facturación YTD {cur_year}", f"{fmt_es_int(cur_ytd_fact)} €", delta_ytd_f, tone_f)
            else:
                render_kpi_card(f"Facturación YTD {cur_year}", "Restringido", "Sin autorización", "neu")
        with k2:
            if has_perm("anual_pv"):
                render_kpi_card(f"Primeras Visitas YTD {cur_year}", fmt_es_int(cur_ytd_pv), delta_ytd_p, tone_p)
            else:
                render_kpi_card(f"Primeras Visitas YTD {cur_year}", "Restringido", "Sin autorización", "neu")
        with k3:
            if has_perm("anual_fact"):
                mtd_delta_f = f"{fmt_es_pct((cur_mtd_fact - prev_mtd_fact) / prev_mtd_fact * 100)} vs mes {cur_year - 1}" if prev_mtd_fact > 0 else "Mes en curso"
                mtd_tone_f = "pos" if (prev_mtd_fact > 0 and cur_mtd_fact >= prev_mtd_fact) else ("neg" if prev_mtd_fact > 0 else "neu")
                render_kpi_card(f"Facturación Mes Actual ({MONTHS_ES[today.month - 1]})", f"{fmt_es_int(cur_mtd_fact)} €", mtd_delta_f, mtd_tone_f)
            else:
                render_kpi_card("Facturación Mes Actual", "Restringido", "Sin autorización", "neu")
        with k4:
            if has_perm("anual_pv"):
                mtd_delta_p = f"{fmt_es_pct((cur_mtd_pv - prev_mtd_pv) / prev_mtd_pv * 100)} vs mes {cur_year - 1}" if prev_mtd_pv > 0 else "Mes en curso"
                mtd_tone_p = "pos" if (prev_mtd_pv > 0 and cur_mtd_pv >= prev_mtd_pv) else ("neg" if prev_mtd_pv > 0 else "neu")
                render_kpi_card(f"Primeras Mes Actual ({MONTHS_ES[today.month - 1]})", fmt_es_int(cur_mtd_pv), mtd_delta_p, mtd_tone_p)
            else:
                render_kpi_card("Primeras Mes Actual", "Restringido", "Sin autorización", "neu")

        st.markdown("<div style='height: 14px;'></div>", unsafe_allow_html=True)

        g1, g2, g3, g4 = st.columns(4)
        with g1:
            with st.container(border=True):
                if has_perm("anual_fact"):
                    render_pace_gauge(pace_ytd_f, "Ritmo Facturación YTD", f"100% = {fmt_es_int(prev_ytd_fact)} €", "g_ytd_f")
                else:
                    render_locked_card("Ritmo Facturación YTD")
        with g2:
            with st.container(border=True):
                if has_perm("anual_fact"):
                    render_pace_gauge(pace_mtd_f, f"Ritmo Facturación {MONTHS_ES[today.month - 1]}", f"100% = {fmt_es_int(prev_mtd_fact)} €", "g_mtd_f")
                else:
                    render_locked_card("Ritmo Facturación Mes")
        with g3:
            with st.container(border=True):
                if has_perm("anual_pv"):
                    render_pace_gauge(pace_ytd_p, "Ritmo Primeras YTD", f"100% = {fmt_es_int(prev_ytd_pv)} visitas", "g_ytd_p")
                else:
                    render_locked_card("Ritmo Primeras YTD")
        with g4:
            with st.container(border=True):
                if has_perm("anual_pv"):
                    render_pace_gauge(pace_mtd_p, f"Ritmo Primeras {MONTHS_ES[today.month - 1]}", f"100% = {fmt_es_int(prev_mtd_pv)} visitas", "g_mtd_p")
                else:
                    render_locked_card("Ritmo Primeras Mes")

        if has_perm("anual_fact") and (is_full_access() or has_perm("export_excel")):
            _, exp_col = st.columns([5.2, 1.8])
            with exp_col:
                xlsx_bytes = build_excel_bytes({
                    "Anual_Facturacion": ds["ingresos_anual_total"],
                    "Anual_Primeras": ds["primera_anual_total"],
                    "Fact_Por_Clinica": ds["ingresos_anual_clinica"],
                    "PV_Por_Clinica": ds["primera_anual_clinica"],
                    "Mensual_Facturacion": ds["ingresos_m_total"],
                    "Mensual_Primeras": ds["primera_m_total"],
                    "Cohortes_LTV": ds["cohort_agg"],
                })
                st.download_button(
                    label="Descargar resumen Excel (.xlsx)",
                    data=xlsx_bytes,
                    file_name=f"Informe_Clinicas_{today.strftime('%Y%m%d')}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    use_container_width=True,
                )

        fact_df = ds["ingresos_anual_total"]
        pv_df = ds["primera_anual_total"]
        c1, c2 = st.columns(2)
        with c1:
            with st.container(border=True):
                if has_perm("anual_fact"):
                    render_annual_bar(fact_df, "Año", "Facturado (€)", "Facturado Total Anual", "Facturado", "anual_fact_tot", is_euro=True)
                else:
                    render_locked_card("Facturado Total Anual")
            with st.container(border=True):
                if has_perm("anual_pv"):
                    render_annual_bar(pv_df, "Año", "Primeras visitas", "Primera Visita Total por Año", "n", "anual_pv_tot", is_euro=False)
                else:
                    render_locked_card("Primera Visita Total por Año")
        with c2:
            with st.container(border=True):
                if has_perm("anual_fact"):
                    render_annual_bar_clinic(ds["ingresos_anual_clinica"], "Año", "Facturado (€)", "Facturado Anual por Clínica", "Facturado", "anual_fact_cli", is_euro=True)
                else:
                    render_locked_card("Facturado Anual por Clínica")
            with st.container(border=True):
                if has_perm("anual_pv"):
                    render_annual_bar_clinic(ds["primera_anual_clinica"], "Año", "Primeras visitas", "Primera Visita Anual por Clínica", "n", "anual_pv_cli", is_euro=False)
                else:
                    render_locked_card("Primera Visita Anual por Clínica")

    # -------------------- 2. Mensual --------------------
    with tabs[1]:
        m_tabs = st.tabs(["Facturación", "Facturación de Primeras", "Primera Visita"])
        with m_tabs[0]:
            if has_perm("mensual_fact"):
                with st.container(border=True):
                    render_monthly_lines_multi(ds["ingresos_m_total"], "Facturado Total por Mes", "Facturado (€)", True, "m_fact_tot")
                with st.container(border=True):
                    render_monthly_lines_by_clinic(ds["ingresos_m_clinica"], "Facturado Mensual por Clínica", "Facturado (€)", True, "m_fact_cli")
            else:
                with st.container(border=True):
                    render_locked_card("Facturación Mensual")
        with m_tabs[1]:
            if has_perm("mensual_fact_pv"):
                with st.container(border=True):
                    render_monthly_lines_multi(ds["primera_fact_m_total"], "Facturado Total de Primeras por Mes", "Facturado (€)", True, "m_pf_tot")
                with st.container(border=True):
                    render_monthly_lines_by_clinic(ds["primera_fact_m_clinica"], "Facturado de Primeras Mensual por Clínica", "Facturado (€)", True, "m_pf_cli")
            else:
                with st.container(border=True):
                    render_locked_card("Facturación Mensual de Primeras")
        with m_tabs[2]:
            if has_perm("mensual_pv"):
                with st.container(border=True):
                    render_monthly_lines_multi(ds["primera_m_total"], "Primera Visita Total por Mes", "Primeras visitas", False, "m_pv_tot")
                with st.container(border=True):
                    render_monthly_lines_by_clinic(ds["primera_m_clinica"], "Primera Visita Mensual por Clínica", "Primeras visitas", False, "m_pv_cli")
            else:
                with st.container(border=True):
                    render_locked_card("Primera Visita Mensual")

    # -------------------- 3. Calendario Facturación --------------------
    with tabs[2]:
        if has_perm("cal_fact"):
            fc_tabs = st.tabs([c.title() for c in visible_clinics])
            for tab, clinic in zip(fc_tabs, visible_clinics):
                with tab:
                    with st.container(border=True):
                        sub = ds["ingresos_calendario"]
                        render_calendar_heat(sub[sub["clinic_name"] == clinic], "effective_date", "Facturado", f"{clinic} · Facturado (€)", f"cal_f_{clinic}", is_euro=True)
        else:
            with st.container(border=True):
                render_locked_card("Calendario Diario de Facturación")

    # -------------------- 4. Calendario Primera Visita --------------------
    with tabs[3]:
        if has_perm("cal_pv"):
            pc_tabs = st.tabs([c.title() for c in visible_clinics])
            for tab, clinic in zip(pc_tabs, visible_clinics):
                with tab:
                    with st.container(border=True):
                        sub = ds["primera_calendario"]
                        render_calendar_heat(sub[sub["clinic_name"] == clinic], "created_at", "n", f"{clinic} · Primera Visita", f"cal_pv_{clinic}", is_euro=False)
        else:
            with st.container(border=True):
                render_locked_card("Calendario Diario de Primera Visita")

    # -------------------- 5. Comparativa de Periodos --------------------
    def compare_sum_df(df: pd.DataFrame, date_col: str, val_col: str, r1: tuple, r2: tuple) -> pd.DataFrame:
        d1 = filter_by_date(df, date_col, r1[0], r1[1]).groupby("clinic_name", as_index=False)[val_col].sum().rename(columns={val_col: "Periodo1"})
        d2 = filter_by_date(df, date_col, r2[0], r2[1]).groupby("clinic_name", as_index=False)[val_col].sum().rename(columns={val_col: "Periodo2"})
        m = pd.merge(d1, d2, on="clinic_name", how="outer").fillna(0)
        return m.sort_values("clinic_name")

    with tabs[4]:
        ps_tabs = st.tabs(["Primera Visita", "Facturación", "Primeras por Referidor Externo", "Facturación por Referidor Externo"])

        with ps_tabs[0]:
            if has_perm("cmp_pv"):
                with st.container(border=True):
                    st.markdown('<div class="section-caption">Parámetros de Comparativa</div>', unsafe_allow_html=True)
                    f1, f2 = st.columns(2)
                    with f1:
                        r1 = st.date_input("Periodo 1:", value=(prev_start, prev_end), key="pv_r1")
                    with f2:
                        r2 = st.date_input("Periodo 2:", value=(ytd_start, today), key="pv_r2")
                if len(r1) == 2 and len(r2) == 2:
                    res = compare_sum_df(ds["primera_calendario"], "created_at", "n", r1, r2)
                    c1, c2 = st.columns(2)
                    with c1:
                        with st.container(border=True):
                            render_period_compare_bar(["Total Clínicas"], [res["Periodo1"].sum()], [res["Periodo2"].sum()],
                                                      "Comparación Total de Primeras Visitas", "Primeras Visitas", False, "cmp_pv_tot")
                    with c2:
                        with st.container(border=True):
                            render_period_compare_bar(res["clinic_name"].tolist(), res["Periodo1"].tolist(), res["Periodo2"].tolist(),
                                                      "Comparación de Primeras Visitas por Clínica", "Primeras Visitas", False, "cmp_pv_cli")
            else:
                with st.container(border=True):
                    render_locked_card("Comparativa de Primera Visita")

        with ps_tabs[1]:
            if has_perm("cmp_fact"):
                with st.container(border=True):
                    st.markdown('<div class="section-caption">Parámetros de Comparativa</div>', unsafe_allow_html=True)
                    f1, f2 = st.columns(2)
                    with f1:
                        r3 = st.date_input("Periodo 1:", value=(prev_start, prev_end), key="f_r1")
                    with f2:
                        r4 = st.date_input("Periodo 2:", value=(ytd_start, today), key="f_r2")
                if len(r3) == 2 and len(r4) == 2:
                    res = compare_sum_df(ds["ingresos_calendario"], "effective_date", "Facturado", r3, r4)
                    if is_full_access() or has_perm("export_excel"):
                        res_export = res.copy()
                        res_export["Diferencia"] = res_export["Periodo2"] - res_export["Periodo1"]
                        st.download_button(
                            label="Exportar comparativa a Excel (.xlsx)",
                            data=build_excel_bytes({"Comparativa_Facturacion": res_export}),
                            file_name=f"Comparativa_Facturacion_{today.strftime('%Y%m%d')}.xlsx",
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        )
                    c1, c2 = st.columns(2)
                    with c1:
                        with st.container(border=True):
                            render_period_compare_bar(["Total Clínicas"], [res["Periodo1"].sum()], [res["Periodo2"].sum()],
                                                      "Comparación Total de Facturación", "Importe (€)", True, "cmp_f_tot")
                    with c2:
                        with st.container(border=True):
                            render_period_compare_bar(res["clinic_name"].tolist(), res["Periodo1"].tolist(), res["Periodo2"].tolist(),
                                                      "Comparación de Facturación por Clínica", "Importe (€)", True, "cmp_f_cli")
            else:
                with st.container(border=True):
                    render_locked_card("Comparativa de Facturación")

        with ps_tabs[2]:
            if has_perm("cmp_pv_ref"):
                with st.container(border=True):
                    st.markdown('<div class="section-caption">Parámetros de Comparativa</div>', unsafe_allow_html=True)
                    f1, f2 = st.columns(2)
                    with f1:
                        pr1 = st.date_input("Periodo 1:", value=(prev_start, prev_end), key="pvref_r1")
                    with f2:
                        pr2 = st.date_input("Periodo 2:", value=(ytd_start, today), key="pvref_r2")
                if len(pr1) == 2 and len(pr2) == 2:
                    df_ref = ds["pacientes_referidor"]
                    d1 = filter_by_date(df_ref, "date", pr1[0], pr1[1])[["clinic_name", "referidor", "n"]].rename(columns={"n": "valor"})
                    d1["periodo"] = 1
                    d2 = filter_by_date(df_ref, "date", pr2[0], pr2[1])[["clinic_name", "referidor", "n"]].rename(columns={"n": "valor"})
                    d2["periodo"] = 2
                    comb = pd.concat([d1, d2], ignore_index=True)
                    c1, c2 = st.columns(2)
                    with c1:
                        with st.container(border=True):
                            render_stacked_total(comb, "Primeras por Referidor Externo", "Primeras visitas", False, "stk_pv_tot")
                    with c2:
                        with st.container(border=True):
                            render_stacked_clinic_timeline(comb, "Primeras por Referidor Externo y Clínica", "Primeras visitas", False, "stk_pv_cli")
            else:
                with st.container(border=True):
                    render_locked_card("Comparativa de Primeras por Referidor Externo")

        with ps_tabs[3]:
            if has_perm("cmp_fact_ref"):
                with st.container(border=True):
                    st.markdown('<div class="section-caption">Parámetros de Comparativa</div>', unsafe_allow_html=True)
                    f1, f2 = st.columns(2)
                    with f1:
                        fr1 = st.date_input("Periodo 1:", value=(prev_start, prev_end), key="fref_r1")
                    with f2:
                        fr2 = st.date_input("Periodo 2:", value=(ytd_start, today), key="fref_r2")
                if len(fr1) == 2 and len(fr2) == 2:
                    df_fref = ds["facturacion_referidor"]
                    d1 = filter_by_date(df_fref, "date", fr1[0], fr1[1])[["clinic_name", "referidor", "amount"]].rename(columns={"amount": "valor"})
                    d1["periodo"] = 1
                    d2 = filter_by_date(df_fref, "date", fr2[0], fr2[1])[["clinic_name", "referidor", "amount"]].rename(columns={"amount": "valor"})
                    d2["periodo"] = 2
                    comb = pd.concat([d1, d2], ignore_index=True)
                    c1, c2 = st.columns(2)
                    with c1:
                        with st.container(border=True):
                            render_stacked_total(comb, "Facturación por Referidor Externo", "Importe (€)", True, "stk_f_tot")
                    with c2:
                        with st.container(border=True):
                            render_stacked_clinic_timeline(comb, "Facturación por Referidor Externo y Clínica", "Importe (€)", True, "stk_f_cli")
            else:
                with st.container(border=True):
                    render_locked_card("Comparativa de Facturación por Referidor Externo")

    # -------------------- 6. Referidores y Campañas --------------------
    with tabs[5]:
        rc_tabs = st.tabs(["Ref. Externo (Primeras Visitas)", "Primera Visita (Campaña)", "Facturación (Tipo Paciente)"])

        with rc_tabs[0]:
            if has_perm("ref_pv"):
                with st.container(border=True):
                    f1, _ = st.columns([1, 2])
                    with f1:
                        st.markdown('<div class="section-caption">Filtro de Periodo</div>', unsafe_allow_html=True)
                        dr5 = st.date_input("Seleccionar Periodo:", value=(ytd_start, today), key="ref_r5")
                if len(dr5) == 2:
                    sub = filter_by_date(ds["pacientes_referidor"], "date", dr5[0], dr5[1])
                    c1, c2 = st.columns(2)
                    with c1:
                        with st.container(border=True):
                            tot = sub.groupby("referidor", as_index=False)["n"].sum()
                            render_pie(tot, "referidor", "n", "Primeras Visitas por Referidor Externo", "pie_ref_tot", radius=["36%", "58%"], mode="int")
                    with c2:
                        with st.container(border=True):
                            cli = sub.groupby(["clinic_name", "referidor"], as_index=False)["n"].sum()
                            render_pie_timeline(cli, "clinic_name", "referidor", "n", "Primeras Visitas por Referidor Externo y Clínica", "pie_ref_cli", radius=["34%", "54%"], mode="int")
            else:
                with st.container(border=True):
                    render_locked_card("Primeras Visitas por Referidor Externo")

        with rc_tabs[1]:
            if has_perm("campanas"):
                c1, c2 = st.columns(2)
                with c1:
                    with st.container(border=True):
                        render_campaign_chart(ds["eficiente_campana_ano"], "Campañas (FACEBOOK ADS, INTERNET, TIKTOK) - Total", "camp_tot")
                    if "LUCERO" in visible_clinics:
                        with st.container(border=True):
                            sub_lu = ds["eficiente_campana_ano_clinica"]
                            render_campaign_chart(sub_lu[sub_lu["name"] == "LUCERO"], "Campañas (FACEBOOK ADS, INTERNET, TIKTOK) - LUCERO", "camp_luc")
                with c2:
                    sub_ce = ds["eficiente_campana_ano_clinica"]
                    if "CENTRAL" in visible_clinics:
                        with st.container(border=True):
                            render_campaign_chart(sub_ce[sub_ce["name"] == "CENTRAL"], "Campañas (FACEBOOK ADS, INTERNET, TIKTOK) - CENTRAL", "camp_cen")
                    if "LEYVA" in visible_clinics:
                        with st.container(border=True):
                            render_campaign_chart(sub_ce[sub_ce["name"] == "LEYVA"], "Campañas (FACEBOOK ADS, INTERNET, TIKTOK) - LEYVA", "camp_ley")
            else:
                with st.container(border=True):
                    render_locked_card("Rendimiento de Campañas")

        with rc_tabs[2]:
            if has_perm("ref_fact_tipo"):
                with st.container(border=True):
                    f1, _ = st.columns([1, 2])
                    with f1:
                        st.markdown('<div class="section-caption">Filtro de Periodo</div>', unsafe_allow_html=True)
                        dr6 = st.date_input("Seleccionar Periodo:", value=(ytd_start, today), key="ref_r6")
                if len(dr6) == 2:
                    sub = filter_by_date(ds["facturacion_tipo_paciente"], "effective_date", dr6[0], dr6[1])
                    c1, c2 = st.columns(2)
                    with c1:
                        with st.container(border=True):
                            tot_amt = sub.groupby("patient_referrer.first_name", as_index=False)["amount"].sum()
                            tot_amt["amount"] = tot_amt["amount"].round(2)
                            render_pie(tot_amt, "patient_referrer.first_name", "amount", "Facturación por Tipo de Pacientes",
                                       "pie_tp_amt", radius=["36%", "58%"], mode="euro")
                    with c2:
                        with st.container(border=True):
                            tot_cnt = sub.groupby("patient_referrer.first_name", as_index=False)["patient_id"].nunique().rename(columns={"patient_id": "patients"})
                            render_pie(tot_cnt, "patient_referrer.first_name", "patients", "Nº Pacientes Pagados por Tipo de Pacientes",
                                       "pie_tp_cnt", radius=["36%", "58%"], mode="int")
            else:
                with st.container(border=True):
                    render_locked_card("Facturación por Tipo de Paciente")

    # -------------------- 7. Frecuencia Horaria --------------------
    with tabs[6]:
        if has_perm("frecuencia"):
            fq_tabs = st.tabs(["Matriz Día × Hora", "Días de Semana", "Horas", "Días de Semana y Horas"])
            with fq_tabs[0]:
                with st.container(border=True):
                    render_weekday_hour_heatmap(ds["weekday_horas"], "Mapa de Calor Semanal · Día vs Hora", "fq_heatmap")
            with fq_tabs[1]:
                c1, c2 = st.columns(2)
                with c1:
                    with st.container(border=True):
                        render_pie(ds["weekday"], "weekdays", "Primeras", "Primeras por Días de Semana (2020 - Actual)",
                                   "fq_wd", rose=True, radius=["16%", "58%"], mode="rose")
                with c2:
                    with st.container(border=True):
                        render_pie_timeline(ds["weekday_clinic"], "name", "weekdays", "Primeras", "Primeras por Clínica y Días de Semana (2020 - Actual)",
                                            "fq_wd_c", rose=True, radius=["16%", "54%"], mode="rose")
            with fq_tabs[2]:
                c1, c2 = st.columns(2)
                with c1:
                    with st.container(border=True):
                        render_simple_bar(ds["horas"], "hour", "Primeras", "Primeras por Horas (2020 - Actual)", "fq_hr")
                with c2:
                    with st.container(border=True):
                        render_bar_timeline(ds["horas_clinic"], "name", "hour", "Primeras", "Primeras por Clínica y Horas (2020 - Actual)", "fq_hr_c")
            with fq_tabs[3]:
                with st.container(border=True):
                    render_bar_timeline(ds["weekday_horas"], "weekday", "hour", "Primeras",
                                        "Primeras por Días de Semana y Horas (2020 - Actual)", "fq_wd_hr", groups_order=DIAS_ES)
                with st.container(border=True):
                    whc = ds["weekday_horas_c"]
                    clinic_cols = [c for c in whc.columns if c not in ("weekday", "hour")]
                    render_grouped_bar_timeline(whc, "weekday", "hour", clinic_cols,
                                                "Primeras por Días, Horas y Clínicas (2020 - Actual)", "fq_wd_hr_c", groups_order=DIAS_ES)
        else:
            with st.container(border=True):
                render_locked_card("Frecuencia Horaria de Primeras Visitas")

    # -------------------- 8. LTV, Retención y Flujo --------------------
    with tabs[7]:
        adv_tabs = st.tabs([
            "Nuevos vs Recurrentes",
            "Cohortes LTV y Conversión",
            "Calidad por Canal (Burbuja)",
            "Flujo de Captación (Sankey)",
        ])

        with adv_tabs[0]:
            if has_perm("ltv_cohortes"):
                with st.container(border=True):
                    render_new_vs_returning(ds["new_vs_ret_daily"], "Composición de Facturación · Pacientes Nuevos vs Recurrentes", "adv_nvr")
            else:
                with st.container(border=True):
                    render_locked_card("Ingresos Nuevos vs Recurrentes")

        with adv_tabs[1]:
            if has_perm("ltv_cohortes"):
                c1, c2 = st.columns(2)
                with c1:
                    with st.container(border=True):
                        render_cohort_ltv_heatmap(ds["cohort_agg"], "Matriz de Cohortes · LTV Acumulado por Paciente", "adv_coh_ltv")
                with c2:
                    with st.container(border=True):
                        render_cohort_conversion(ds["cohort_agg"], "Tasa de Conversión a Pago y Ticket Medio por Cohorte", "adv_coh_conv")
            else:
                with st.container(border=True):
                    render_locked_card("Cohortes LTV y Conversión")

        with adv_tabs[2]:
            if has_perm("calidad_canal"):
                with st.container(border=True):
                    f1, _ = st.columns([1, 2])
                    with f1:
                        st.markdown('<div class="section-caption">Periodo de Análisis</div>', unsafe_allow_html=True)
                        bub_range = st.date_input("Seleccionar Periodo:", value=(prev_start, today), key="bub_r")
                if len(bub_range) == 2:
                    sub_b = filter_by_date(ds["captacion_calidad"], "date", bub_range[0], bub_range[1])
                    with st.container(border=True):
                        render_channel_bubble(sub_b, "Matriz Volumen vs Calidad por Canal de Captación", "adv_bubble")
            else:
                with st.container(border=True):
                    render_locked_card("Calidad por Canal (Burbuja)")

        with adv_tabs[3]:
            if has_perm("sankey"):
                with st.container(border=True):
                    st.markdown('<div class="section-caption">Parámetros del Flujo Sankey</div>', unsafe_allow_html=True)
                    f1, f2 = st.columns([1.4, 1])
                    with f1:
                        sk_range = st.date_input("Seleccionar Periodo:", value=(ytd_start, today), key="sk_r")
                    with f2:
                        sk_metric_lbl = st.radio("Métrica del Flujo:", ["Nº Pacientes", "Facturación (€)"], horizontal=True, key="sk_m")
                if len(sk_range) == 2:
                    sub_s = filter_by_date(ds["captacion_calidad"], "date", sk_range[0], sk_range[1])
                    metric_col = "n_patients" if sk_metric_lbl == "Nº Pacientes" else "amount_total"
                    with st.container(border=True):
                        render_sankey(sub_s, metric_col, f"Flujo de Captación y Conversión ({sk_metric_lbl})", f"adv_sankey_{metric_col}")
            else:
                with st.container(border=True):
                    render_locked_card("Flujo de Captación (Sankey)")


st.markdown(
    f'<div class="app-footer">'
    f'<span>Salud Dental Blanco · Cuadro de Mando Unificado · {year_span}</span>'
    f'<span>Autor: <strong>Hao Li</strong></span>'
    f'</div>',
    unsafe_allow_html=True,
)
        else:
            with st.container(border=True):
                render_locked_card("Flujo de Captación (Sankey)")


# ============================================================================
# 页脚署名
# ============================================================================
st.markdown(
    f'<div class="app-footer">'
    f'<span>Cuadro de Mando Clínicas · {year_span}</span>'
    f'<span>Autor: <strong>Hao Li</strong></span>'
    f'</div>',
    unsafe_allow_html=True,
)

