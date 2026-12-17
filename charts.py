import math
from datetime import date, timedelta
import pandas as pd
import streamlit as st
from streamlit_echarts import JsCode, st_echarts
from data_pipeline import DIAS_ES, MONTHS_ES, PALETTE, today_madrid

FONT_CFG = {"fontFamily": "Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"}

EURO_JS = JsCode(r"""
function(v){
  var n = Number(v);
  if (isNaN(n)) return '';
  var p = n.toFixed(2).split('.');
  p[0] = p[0].replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  return p[0] + ',' + p[1] + ' €';
}
""")

INT_JS = JsCode(r"""
function(v){
  var n = Number(v);
  if (isNaN(n)) return '';
  return Math.round(n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
}
""")

PCT_JS = JsCode(r"""
function(v){
  var n = Number(v);
  if (isNaN(n)) return '';
  return n.toFixed(1).replace('.', ',') + '%';
}
""")

EURO_LABEL_JS = JsCode(r"""
function(p){
  var v = (p && typeof p === 'object' && p.value !== undefined) ? Number(p.value) : Number(p);
  if (isNaN(v)) return '';
  if (Math.abs(v) >= 1000000) {
    return (v / 1000000).toFixed(2).replace('.', ',') + 'M €';
  }
  if (Math.abs(v) >= 1000) {
    var k = Math.round(v / 1000).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return k + 'k €';
  }
  return Math.round(v).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.') + ' €';
}
""")

AXIS_EURO_JS = JsCode(r"""
function(v){
  var n = Number(v);
  if (isNaN(n)) return '';
  if (n === 0) return '0 €';
  if (Math.abs(n) >= 1000000) {
    var m = n / 1000000;
    return (Number.isInteger(m) ? m.toFixed(0) : m.toFixed(1).replace('.', ',')) + 'M €';
  }
  if (Math.abs(n) >= 1000) {
    return Math.round(n / 1000).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.') + 'k €';
  }
  return Math.round(n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.') + ' €';
}
""")

INT_LABEL_JS = JsCode(r"""
function(p){
  var v = (p && typeof p === 'object' && p.value !== undefined) ? Number(p.value) : Number(p);
  if (isNaN(v)) return '';
  return Math.round(v).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
}
""")

CAL_TOOLTIP_EURO_JS = JsCode(r"""
function(p){
  var parts = Number(p.value[1]).toFixed(2).split('.');
  parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  return '<b>Fecha:</b> ' + p.value[0] + '<br/><b>Facturado:</b> ' + parts[0] + ',' + parts[1] + ' €';
}
""")

CAL_TOOLTIP_INT_JS = JsCode(r"""
function(p){
  var v = Math.round(Number(p.value[1])).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  return '<b>Fecha:</b> ' + p.value[0] + '<br/><b>Visitas:</b> ' + v;
}
""")

PIE_INT_LBL_JS = JsCode(r"""
function(p){
  var v = Math.round(Number(p.value)).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  var pct = Number(p.percent).toFixed(1).replace('.', ',');
  return p.name + ' (' + v + ')\n' + pct + '%';
}
""")

PIE_ROSE_LBL_JS = JsCode(r"""
function(p){
  var v = Math.round(Number(p.value)).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  var pct = Number(p.percent).toFixed(1).replace('.', ',');
  return p.name + ' ' + v + '\n' + pct + '%';
}
""")

PIE_EURO_LBL_JS = JsCode(r"""
function(p){
  var parts = Number(p.value).toFixed(2).split('.');
  parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  var pct = Number(p.percent).toFixed(1).replace('.', ',');
  return p.name + ' (' + parts[0] + ',' + parts[1] + ' €)\n' + pct + '%';
}
""")

PIE_TOOLTIP_EURO_JS = JsCode(r"""
function(p){
  var parts = Number(p.value).toFixed(2).split('.');
  parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  var pct = Number(p.percent).toFixed(1).replace('.', ',');
  return '<b>' + p.name + '</b><br/>' + parts[0] + ',' + parts[1] + ' € (' + pct + '%)';
}
""")

PIE_TOOLTIP_INT_JS = JsCode(r"""
function(p){
  var v = Math.round(Number(p.value)).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  var pct = Number(p.percent).toFixed(1).replace('.', ',');
  return '<b>' + p.name + '</b><br/>' + v + ' (' + pct + '%)';
}
""")

GAUGE_DETAIL_JS = JsCode(r"""
function(v){
  return Number(v).toFixed(1).replace('.', ',') + '%';
}
""")

SANKEY_LBL_JS = JsCode(r"""
function(p){
  var s = String(p.name || '');
  var idx = s.indexOf('::');
  return idx >= 0 ? s.slice(idx + 2) : s;
}
""")

SANKEY_TIP_INT_JS = JsCode(r"""
function(p){
  function clean(s){ var i = String(s).indexOf('::'); return i >= 0 ? String(s).slice(i + 2) : String(s); }
  if (p.dataType === 'edge') {
    var v = Math.round(Number(p.value)).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return '<b>' + clean(p.data.source) + ' → ' + clean(p.data.target) + '</b><br/>Pacientes: ' + v;
  }
  var nv = Math.round(Number(p.value)).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  return '<b>' + clean(p.name) + '</b><br/>Total: ' + nv + ' pacientes';
}
""")

SANKEY_TIP_EURO_JS = JsCode(r"""
function(p){
  function clean(s){ var i = String(s).indexOf('::'); return i >= 0 ? String(s).slice(i + 2) : String(s); }
  function eur(val){
    var pts = Number(val).toFixed(2).split('.');
    pts[0] = pts[0].replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return pts[0] + ',' + pts[1] + ' €';
  }
  if (p.dataType === 'edge') {
    return '<b>' + clean(p.data.source) + ' → ' + clean(p.data.target) + '</b><br/>Facturación: ' + eur(p.value);
  }
  return '<b>' + clean(p.name) + '</b><br/>Total: ' + eur(p.value);
}
""")

BUBBLE_TIP_JS = JsCode(r"""
function(p){
  var d = p.data;
  function eur(val){
    var pts = Number(val).toFixed(2).split('.');
    pts[0] = pts[0].replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return pts[0] + ',' + pts[1] + ' €';
  }
  function intf(val){ return Math.round(Number(val)).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.'); }
  return '<b>' + d[3] + '</b><br/>'
       + 'Primeras Visitas: ' + intf(d[0]) + '<br/>'
       + 'LTV Medio / Paciente: ' + eur(d[1]) + '<br/>'
       + 'Facturación Total: ' + eur(d[2]) + '<br/>'
       + 'Conversión a Pago: ' + Number(d[4]).toFixed(1).replace('.', ',') + '%';
}
""")


def _clean_vals(series) -> list:
    return [None if pd.isna(v) else round(float(v), 2) for v in series]


def _empty_msg():
    st.info("No hay datos disponibles para el criterio seleccionado.")


def _timeline_cfg(data_list: list) -> dict:
    return {
        "axisType": "category",
        "autoPlay": False,
        "data": data_list,
        "bottom": 8,
        "left": 35,
        "right": 35,
        "lineStyle": {"color": "#CBD5E1"},
        "controlStyle": {"color": "#1B4965", "borderColor": "#1B4965"},
        "itemStyle": {"color": "#94A3B8"},
        "checkpointStyle": {"color": "#1B4965", "borderColor": "#1B4965"},
        "label": {"interval": 0, "color": "#475569", "fontSize": 11, "fontWeight": 500},
    }


def render_calendar_heat(df: pd.DataFrame, date_col: str, val_col: str, title_sub: str, key: str, is_euro: bool = False):
    d = df.dropna(subset=[date_col, val_col]).copy()
    if d.empty:
        return _empty_msg()
    d["date_str"] = pd.to_datetime(d[date_col]).dt.strftime("%Y-%m-%d")
    d["year"] = pd.to_datetime(d[date_col]).dt.strftime("%Y")
    d["val"] = pd.to_numeric(d[val_col], errors="coerce").fillna(0)
    d = d.sort_values("date_str")

    years = sorted(d["year"].unique())
    max_val = max(1, math.ceil(float(d["val"].max())))

    calendars = [
        {
            "range": y,
            "cellSize": ["auto", 15],
            "top": 100 + 155 * i,
            "left": 60,
            "right": 25,
            "itemStyle": {"borderWidth": 0.6, "borderColor": "#E2E8F0", "color": "#F8FAFC"},
            "splitLine": {"show": True, "lineStyle": {"color": "#94A3B8", "width": 1}},
            "yearLabel": {"show": True, "color": "#334155", "fontWeight": "bold", "fontSize": 13},
            "monthLabel": {"margin": 5, "nameMap": MONTHS_ES, "color": "#475569", "fontSize": 11},
            "dayLabel": {"firstDay": 1, "nameMap": ["D", "L", "M", "X", "J", "V", "S"], "color": "#64748B", "fontSize": 10},
        }
        for i, y in enumerate(years)
    ]

    series = [
        {
            "name": y,
            "type": "heatmap",
            "coordinateSystem": "calendar",
            "calendarIndex": i,
            "data": [[r["date_str"], round(float(r["val"]), 2)] for _, r in d[d["year"] == y].iterrows()],
        }
        for i, y in enumerate(years)
    ]

    option = {
        "textStyle": FONT_CFG,
        "title": {
            "text": f"Calendario Diario · {title_sub}",
            "left": 12,
            "top": 8,
            "textStyle": {"fontSize": 15, "fontWeight": "bold", "color": "#1E293B"},
        },
        "tooltip": {"trigger": "item", "formatter": CAL_TOOLTIP_EURO_JS if is_euro else CAL_TOOLTIP_INT_JS},
        "visualMap": {
            "min": 0,
            "max": max_val,
            "calculable": True,
            "orient": "horizontal",
            "top": 40,
            "left": 12,
            "itemWidth": 14,
            "itemHeight": 180,
            "formatter": AXIS_EURO_JS if is_euro else INT_JS,
            "inRange": {"color": ["#FEF9C3", "#FDBA74", "#F97316", "#DC2626", "#991B1B"]},
        },
        "calendar": calendars,
        "series": series,
    }
    height_px = max(480, 145 + 158 * len(years))
    st_echarts(option, height=f"{height_px}px", key=key)


def render_pace_gauge(pace_pct: float, title: str, subtext: str, key: str):
    capped = max(0.0, min(150.0, float(pace_pct)))
    option = {
        "textStyle": FONT_CFG,
        "title": {
            "text": title,
            "subtext": subtext,
            "left": "center",
            "top": 2,
            "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"},
            "subtextStyle": {"fontSize": 11, "color": "#64748B"},
        },
        "series": [{
            "type": "gauge",
            "startAngle": 200,
            "endAngle": -20,
            "min": 0,
            "max": 150,
            "center": ["50%", "66%"],
            "radius": "86%",
            "axisLine": {
                "lineStyle": {
                    "width": 16,
                    "color": [[0.53, "#E76F51"], [0.67, "#E9C46A"], [1, "#2A9D8F"]],
                }
            },
            "pointer": {"itemStyle": {"color": "#1B4965"}, "length": "58%", "width": 5},
            "axisTick": {"distance": -16, "length": 5, "lineStyle": {"color": "#fff", "width": 1}},
            "splitLine": {"distance": -16, "length": 16, "lineStyle": {"color": "#fff", "width": 2}},
            "axisLabel": {"color": "#64748B", "distance": 20, "fontSize": 10},
            "detail": {
                "valueAnimation": True,
                "formatter": GAUGE_DETAIL_JS,
                "color": "#0F172A",
                "fontSize": 22,
                "fontWeight": 700,
                "offsetCenter": [0, "24%"],
            },
            "data": [{"value": round(capped, 1)}],
        }],
    }
    st_echarts(option, height="270px", key=key)


def render_annual_bar(df: pd.DataFrame, xlab: str, ylab: str, title: str, val_col: str, key: str, is_euro: bool = False):
    if df.empty:
        return _empty_msg()
    tooltip = {"trigger": "item", "valueFormatter": EURO_JS if is_euro else INT_JS}
    y_axis = {
        "type": "value",
        "splitLine": {"lineStyle": {"type": "dashed", "color": "#E2E8F0"}},
        "axisLabel": {"color": "#64748B", "fontSize": 11, "formatter": AXIS_EURO_JS if is_euro else INT_JS},
    }

    option = {
        "textStyle": FONT_CFG,
        "color": PALETTE,
        "title": {
            "text": title,
            "subtext": ylab,
            "left": "center",
            "top": 4,
            "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"},
            "subtextStyle": {"fontSize": 11, "color": "#64748B"},
        },
        "tooltip": tooltip,
        "grid": {"top": 68, "bottom": 30, "left": 20, "right": 20, "containLabel": True},
        "xAxis": {
            "type": "category",
            "data": [str(y) for y in df["year"]],
            "axisLabel": {"interval": 0, "color": "#475569", "fontSize": 11},
        },
        "yAxis": y_axis,
        "series": [{
            "type": "bar",
            "barMaxWidth": 42,
            "data": _clean_vals(df[val_col]),
            "itemStyle": {"borderRadius": [6, 6, 0, 0]},
            "label": {
                "show": True,
                "position": "top",
                "fontSize": 10.5,
                "color": "#334155",
                "formatter": EURO_LABEL_JS if is_euro else INT_LABEL_JS,
            },
            "labelLayout": {"hideOverlap": True},
        }],
    }
    st_echarts(option, height="390px", key=key)


def render_annual_bar_clinic(df: pd.DataFrame, xlab: str, ylab: str, title: str, val_col: str, key: str, is_euro: bool = False):
    if df.empty:
        return _empty_msg()
    clinics = sorted(df["name"].unique())
    years = sorted(df["year"].unique())
    options = []
    for c in clinics:
        sub = df[df["name"] == c].set_index("year")
        vals = [None if y not in sub.index else round(float(sub.loc[y, val_col]), 2) for y in years]
        options.append({"series": [{"data": vals}]})

    tooltip = {"trigger": "item", "valueFormatter": EURO_JS if is_euro else INT_JS}
    y_axis = {
        "type": "value",
        "splitLine": {"lineStyle": {"type": "dashed", "color": "#E2E8F0"}},
        "axisLabel": {"color": "#64748B", "fontSize": 11, "formatter": AXIS_EURO_JS if is_euro else INT_JS},
    }

    option = {
        "baseOption": {
            "textStyle": FONT_CFG,
            "timeline": _timeline_cfg(clinics),
            "color": PALETTE,
            "title": {
                "text": title,
                "subtext": ylab,
                "left": "center",
                "top": 4,
                "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"},
                "subtextStyle": {"fontSize": 11, "color": "#64748B"},
            },
            "tooltip": tooltip,
            "grid": {"top": 68, "bottom": 68, "left": 20, "right": 20, "containLabel": True},
            "xAxis": {
                "type": "category",
                "data": [str(y) for y in years],
                "axisLabel": {"interval": 0, "color": "#475569", "fontSize": 11},
            },
            "yAxis": y_axis,
            "series": [{
                "type": "bar",
                "barMaxWidth": 42,
                "itemStyle": {"borderRadius": [6, 6, 0, 0]},
                "label": {
                    "show": True,
                    "position": "top",
                    "fontSize": 10.5,
                    "color": "#334155",
                    "formatter": EURO_LABEL_JS if is_euro else INT_LABEL_JS,
                },
                "labelLayout": {"hideOverlap": True},
            }],
        },
        "options": options,
    }
    st_echarts(option, height="390px", key=key)


def _styled_year_series_templates(cols: list[str]) -> list[dict]:
    n_cols = len(cols)
    muted_colors = ["#94A3B8", "#A1A1AA", "#64748B", "#8B5CF6", "#EC4899", "#0284C7", "#D97706"]
    series_list = []
    for i, col in enumerate(cols):
        if i == n_cols - 1:
            s = {
                "name": col, "type": "line", "smooth": 0.25, "symbol": "circle",
                "symbolSize": 6, "showSymbol": False, "z": 10,
                "itemStyle": {"color": "#1B4965"},
                "lineStyle": {"width": 3.2, "color": "#1B4965"},
                "areaStyle": {
                    "color": {
                        "type": "linear", "x": 0, "y": 0, "x2": 0, "y2": 1,
                        "colorStops": [
                            {"offset": 0, "color": "rgba(27,73,101,0.16)"},
                            {"offset": 1, "color": "rgba(27,73,101,0.01)"},
                        ],
                    }
                },
            }
        elif i == n_cols - 2:
            s = {
                "name": col, "type": "line", "smooth": 0.25, "symbol": "circle",
                "symbolSize": 5, "showSymbol": False, "z": 9,
                "itemStyle": {"color": "#2A9D8F"}, "lineStyle": {"width": 2.4, "color": "#2A9D8F"},
            }
        elif i == n_cols - 3:
            s = {
                "name": col, "type": "line", "smooth": 0.25, "symbol": "circle",
                "symbolSize": 5, "showSymbol": False, "z": 8,
                "itemStyle": {"color": "#E76F51"}, "lineStyle": {"width": 2.0, "color": "#E76F51"},
            }
        else:
            c_hex = muted_colors[i % len(muted_colors)]
            s = {
                "name": col, "type": "line", "smooth": 0.25, "symbol": "circle",
                "symbolSize": 4, "showSymbol": False, "z": 3,
                "itemStyle": {"color": c_hex},
                "lineStyle": {"width": 1.4, "color": c_hex, "opacity": 0.72},
            }
        series_list.append(s)
    return series_list


def render_monthly_lines_multi(df: pd.DataFrame, title: str, ylab: str, is_euro: bool, key: str):
    cols = [c for c in df.columns if c.startswith("Año ")]
    if df.empty or not cols:
        return _empty_msg()
    d = df.sort_values("month")
    series = _styled_year_series_templates(cols)
    for s, col in zip(series, cols):
        s["data"] = _clean_vals(d[col])

    tooltip = {
        "trigger": "axis",
        "backgroundColor": "rgba(255,255,255,0.96)",
        "borderColor": "#E2E8F0",
        "textStyle": {"color": "#1E293B", "fontSize": 12},
        "valueFormatter": EURO_JS if is_euro else INT_JS,
    }
    y_axis = {
        "type": "value",
        "splitLine": {"lineStyle": {"type": "dashed", "color": "#E2E8F0"}},
        "axisLabel": {"color": "#64748B", "fontSize": 11, "formatter": AXIS_EURO_JS if is_euro else INT_JS},
    }

    option = {
        "textStyle": FONT_CFG,
        "title": {
            "text": title,
            "subtext": ylab,
            "left": "center",
            "top": 4,
            "textStyle": {"fontSize": 15, "fontWeight": "600", "color": "#1E293B"},
            "subtextStyle": {"fontSize": 11, "color": "#64748B"},
        },
        "tooltip": tooltip,
        "legend": {
            "show": True, "type": "plain", "top": 52, "left": "center",
            "itemWidth": 18, "itemHeight": 8, "itemGap": 14,
        },
        "grid": {"top": 100, "bottom": 25, "left": 25, "right": 25, "containLabel": True},
        "xAxis": {
            "type": "category",
            "data": MONTHS_ES,
            "axisLine": {"lineStyle": {"color": "#CBD5E1"}},
            "axisTick": {"alignWithLabel": True},
            "axisLabel": {"interval": 0, "color": "#475569", "fontSize": 11},
            "axisPointer": {"show": True, "type": "line", "lineStyle": {"color": "#94A3B8", "type": "dashed"}},
        },
        "yAxis": y_axis,
        "series": series,
    }
    st_echarts(option, height="450px", key=key)


def render_monthly_lines_by_clinic(df: pd.DataFrame, title: str, ylab: str, is_euro: bool, key: str):
    cols = [c for c in df.columns if c.startswith("Año ")]
    if df.empty or not cols:
        return _empty_msg()
    clinics = sorted(df["clinic_name"].unique())
    templates = _styled_year_series_templates(cols)

    options = []
    for c in clinics:
        sub = df[df["clinic_name"] == c].sort_values("month")
        options.append({"series": [{"data": _clean_vals(sub[col])} for col in cols]})

    tooltip = {
        "trigger": "axis",
        "backgroundColor": "rgba(255,255,255,0.96)",
        "borderColor": "#E2E8F0",
        "textStyle": {"color": "#1E293B", "fontSize": 12},
        "valueFormatter": EURO_JS if is_euro else INT_JS,
    }
    y_axis = {
        "type": "value",
        "splitLine": {"lineStyle": {"type": "dashed", "color": "#E2E8F0"}},
        "axisLabel": {"color": "#64748B", "fontSize": 11, "formatter": AXIS_EURO_JS if is_euro else INT_JS},
    }

    option = {
        "baseOption": {
            "textStyle": FONT_CFG,
            "timeline": _timeline_cfg(clinics),
            "title": {
                "text": title,
                "subtext": ylab,
                "left": "center",
                "top": 4,
                "textStyle": {"fontSize": 15, "fontWeight": "600", "color": "#1E293B"},
                "subtextStyle": {"fontSize": 11, "color": "#64748B"},
            },
            "tooltip": tooltip,
            "legend": {
                "show": True, "type": "plain", "top": 52, "left": "center",
                "itemWidth": 18, "itemHeight": 8, "itemGap": 14,
            },
            "grid": {"top": 100, "bottom": 68, "left": 25, "right": 25, "containLabel": True},
            "xAxis": {
                "type": "category", "data": MONTHS_ES,
                "axisLine": {"lineStyle": {"color": "#CBD5E1"}},
                "axisTick": {"alignWithLabel": True},
                "axisLabel": {"interval": 0, "color": "#475569", "fontSize": 11},
                "axisPointer": {"show": True, "type": "line", "lineStyle": {"color": "#94A3B8", "type": "dashed"}},
            },
            "yAxis": y_axis,
            "series": templates,
        },
        "options": options,
    }
    st_echarts(option, height="470px", key=key)


def _pie_formatters(mode: str):
    if mode == "euro":
        return PIE_EURO_LBL_JS, PIE_TOOLTIP_EURO_JS
    if mode == "rose":
        return PIE_ROSE_LBL_JS, PIE_TOOLTIP_INT_JS
    return PIE_INT_LBL_JS, PIE_TOOLTIP_INT_JS


def render_pie(df: pd.DataFrame, name_col: str, val_col: str, title: str,
               key: str, rose: bool = False, radius=None, mode: str = "int"):
    if df.empty:
        return _empty_msg()
    lbl_js, tip_js = _pie_formatters(mode)
    data = [{"name": str(r[name_col]), "value": round(float(r[val_col]), 2)} for _, r in df.iterrows()]
    series_cfg = {
        "type": "pie",
        "center": ["50%", "54%"],
        "data": data,
        "label": {"show": True, "formatter": lbl_js, "position": "outside", "fontSize": 11, "color": "#334155"},
        "labelLine": {"length": 12, "length2": 10},
        "labelLayout": {"hideOverlap": True},
    }
    if rose:
        series_cfg["roseType"] = "radius"
    series_cfg["radius"] = radius if radius else ["16%", "58%"]

    option = {
        "textStyle": FONT_CFG,
        "color": PALETTE,
        "title": {"text": title, "left": "center", "top": 6, "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"}},
        "tooltip": {"trigger": "item", "formatter": tip_js},
        "series": [series_cfg],
    }
    st_echarts(option, height="460px", key=key)


def render_pie_timeline(df: pd.DataFrame, group_col: str, name_col: str, val_col: str,
                        title: str, key: str, rose: bool = False, radius=None, mode: str = "int"):
    if df.empty:
        return _empty_msg()
    lbl_js, tip_js = _pie_formatters(mode)
    groups = sorted(df[group_col].unique())
    options = []
    for g in groups:
        sub = df[df[group_col] == g]
        options.append({
            "series": [{"data": [{"name": str(r[name_col]), "value": round(float(r[val_col]), 2)} for _, r in sub.iterrows()]}]
        })
    series_tpl = {
        "type": "pie",
        "center": ["50%", "50%"],
        "label": {"show": True, "formatter": lbl_js, "position": "outside", "fontSize": 11, "color": "#334155"},
        "labelLine": {"length": 10, "length2": 8},
        "labelLayout": {"hideOverlap": True},
    }
    if rose:
        series_tpl["roseType"] = "radius"
    series_tpl["radius"] = radius if radius else ["16%", "54%"]

    option = {
        "baseOption": {
            "textStyle": FONT_CFG,
            "timeline": _timeline_cfg([str(g) for g in groups]),
            "color": PALETTE,
            "title": {"text": title, "left": "center", "top": 6, "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"}},
            "tooltip": {"trigger": "item", "formatter": tip_js},
            "series": [series_tpl],
        },
        "options": options,
    }
    st_echarts(option, height="460px", key=key)


def render_simple_bar(df: pd.DataFrame, x_col: str, y_col: str, title: str, key: str):
    if df.empty:
        return _empty_msg()
    option = {
        "textStyle": FONT_CFG,
        "color": PALETTE,
        "title": {"text": title, "left": "center", "top": 6, "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"}},
        "tooltip": {"trigger": "axis", "valueFormatter": INT_JS},
        "grid": {"top": 58, "bottom": 30, "left": 25, "right": 20, "containLabel": True},
        "xAxis": {"type": "category", "data": [str(x) for x in df[x_col]], "axisLabel": {"interval": 0, "color": "#475569"}},
        "yAxis": {
            "type": "value",
            "splitLine": {"lineStyle": {"type": "dashed", "color": "#E2E8F0"}},
            "axisLabel": {"color": "#64748B", "fontSize": 11, "formatter": INT_JS},
        },
        "series": [{"type": "bar", "data": _clean_vals(df[y_col]), "itemStyle": {"borderRadius": [4, 4, 0, 0]}}],
    }
    st_echarts(option, height="430px", key=key)


def render_bar_timeline(df: pd.DataFrame, group_col: str, x_col: str, y_col: str, title: str, key: str, groups_order=None):
    if df.empty:
        return _empty_msg()
    present = set(df[group_col].dropna().unique())
    groups = [g for g in groups_order if g in present] if groups_order else sorted(present)
    if not groups:
        return _empty_msg()
    x_cats = sorted(df[x_col].unique())
    options = []
    for g in groups:
        sub = df[df[group_col] == g].set_index(x_col)
        vals = [0 if x not in sub.index else round(float(sub.loc[x, y_col]), 2) for x in x_cats]
        options.append({"series": [{"data": vals}]})

    option = {
        "baseOption": {
            "textStyle": FONT_CFG,
            "timeline": _timeline_cfg([str(g) for g in groups]),
            "color": PALETTE,
            "title": {"text": title, "left": "center", "top": 6, "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"}},
            "tooltip": {"trigger": "axis", "valueFormatter": INT_JS},
            "grid": {"top": 58, "bottom": 68, "left": 25, "right": 20, "containLabel": True},
            "xAxis": {"type": "category", "data": [str(x) for x in x_cats], "axisLabel": {"interval": 0, "color": "#475569"}},
            "yAxis": {
                "type": "value",
                "splitLine": {"lineStyle": {"type": "dashed", "color": "#E2E8F0"}},
                "axisLabel": {"color": "#64748B", "fontSize": 11, "formatter": INT_JS},
            },
            "series": [{"type": "bar", "itemStyle": {"borderRadius": [4, 4, 0, 0]}}],
        },
        "options": options,
    }
    st_echarts(option, height="440px", key=key)


def render_grouped_bar_timeline(df: pd.DataFrame, group_col: str, x_col: str, series_cols: list[str], title: str, key: str, groups_order=None):
    if df.empty or not series_cols:
        return _empty_msg()
    present = set(df[group_col].dropna().unique())
    groups = [g for g in groups_order if g in present] if groups_order else sorted(present)
    if not groups:
        return _empty_msg()
    x_cats = sorted(df[x_col].unique())
    options = []
    for g in groups:
        sub = df[df[group_col] == g].set_index(x_col)
        s_data = []
        for col in series_cols:
            vals = [0 if x not in sub.index else round(float(sub.loc[x, col]), 2) for x in x_cats]
            s_data.append({"data": vals})
        options.append({"series": s_data})

    option = {
        "baseOption": {
            "textStyle": FONT_CFG,
            "timeline": _timeline_cfg([str(g) for g in groups]),
            "color": PALETTE,
            "title": {"text": title, "left": "center", "top": 6, "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"}},
            "tooltip": {"trigger": "axis", "valueFormatter": INT_JS},
            "legend": {"show": True, "type": "plain", "top": 38, "left": "center"},
            "grid": {"top": 82, "bottom": 68, "left": 25, "right": 20, "containLabel": True},
            "xAxis": {"type": "category", "data": [str(x) for x in x_cats], "axisLabel": {"interval": 0, "color": "#475569"}},
            "yAxis": {
                "type": "value",
                "splitLine": {"lineStyle": {"type": "dashed", "color": "#E2E8F0"}},
                "axisLabel": {"color": "#64748B", "fontSize": 11, "formatter": INT_JS},
            },
            "series": [{"name": str(col), "type": "bar"} for col in series_cols],
        },
        "options": options,
    }
    st_echarts(option, height="450px", key=key)


def render_weekday_hour_heatmap(df: pd.DataFrame, title: str, key: str):
    if df.empty:
        return _empty_msg()
    hours = sorted(df["hour"].dropna().unique())
    hour_labels = [f"{int(h):02d}h" for h in hours]
    days_rev = list(reversed(DIAS_ES))

    lookup = {(str(r["weekday"]), int(r["hour"])): int(r["Primeras"]) for _, r in df.iterrows()}
    pts = []
    max_v = 1
    for yi, dname in enumerate(days_rev):
        for xi, h in enumerate(hours):
            val = lookup.get((dname, int(h)), 0)
            if val > max_v:
                max_v = val
            pts.append([xi, yi, val])

    tip_js = JsCode(r"""
    function(p){
      var v = Math.round(Number(p.value[2])).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
      return '<b>' + p.name + '</b><br/>Primeras Visitas: ' + v;
    }
    """)

    option = {
        "textStyle": FONT_CFG,
        "title": {
            "text": title,
            "subtext": "Concentración horaria de primeras visitas (2020 - Actual)",
            "left": "center",
            "top": 4,
            "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"},
            "subtextStyle": {"fontSize": 11, "color": "#64748B"},
        },
        "tooltip": {"position": "top", "formatter": tip_js},
        "grid": {"top": 68, "bottom": 62, "left": 25, "right": 25, "containLabel": True},
        "xAxis": {"type": "category", "data": hour_labels, "splitArea": {"show": True}, "axisLabel": {"interval": 0, "color": "#475569"}},
        "yAxis": {"type": "category", "data": days_rev, "splitArea": {"show": True}, "axisLabel": {"interval": 0, "color": "#475569"}},
        "visualMap": {
            "min": 0,
            "max": max_v,
            "calculable": True,
            "orient": "horizontal",
            "left": "center",
            "bottom": 8,
            "itemWidth": 14,
            "itemHeight": 200,
            "formatter": INT_JS,
            "inRange": {"color": ["#F8FAFC", "#BAE6FD", "#38BDF8", "#0284C7", "#1B4965"]},
        },
        "series": [{
            "name": "Primeras",
            "type": "heatmap",
            "data": pts,
            "label": {"show": True, "fontSize": 10.5, "formatter": JsCode("function(p){ return p.value[2] > 0 ? Math.round(p.value[2]).toString().replace(/\\B(?=(\\d{3})+(?!\\d))/g, '.') : ''; }")},
            "emphasis": {"itemStyle": {"shadowBlur": 8, "shadowColor": "rgba(15,23,42,0.25)"}},
        }],
    }
    st_echarts(option, height="460px", key=key)


def render_period_compare_bar(cats: list[str], p1_vals: list[float], p2_vals: list[float],
                              title: str, ylab: str, is_euro: bool, key: str):
    if not cats:
        return _empty_msg()
    tooltip = {"trigger": "axis", "valueFormatter": EURO_JS if is_euro else INT_JS}
    y_axis = {
        "type": "value",
        "splitLine": {"lineStyle": {"type": "dashed", "color": "#E2E8F0"}},
        "axisLabel": {"color": "#64748B", "fontSize": 11, "formatter": AXIS_EURO_JS if is_euro else INT_JS},
    }
    lbl_fmt = EURO_LABEL_JS if is_euro else INT_LABEL_JS

    option = {
        "textStyle": FONT_CFG,
        "color": PALETTE,
        "title": {
            "text": title,
            "subtext": ylab,
            "left": "center",
            "top": 4,
            "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"},
            "subtextStyle": {"fontSize": 11, "color": "#64748B"},
        },
        "tooltip": tooltip,
        "legend": {"top": 50, "type": "plain", "left": "center"},
        "grid": {"top": 92, "bottom": 30, "left": 25, "right": 20, "containLabel": True},
        "xAxis": {"type": "category", "data": cats, "axisLabel": {"interval": 0, "color": "#475569"}},
        "yAxis": y_axis,
        "series": [
            {"name": "Periodo 1", "type": "bar", "barMaxWidth": 45, "data": [round(float(v), 2) for v in p1_vals],
             "itemStyle": {"borderRadius": [6, 6, 0, 0]},
             "label": {"show": True, "position": "top", "fontSize": 11, "formatter": lbl_fmt},
             "labelLayout": {"hideOverlap": True}},
            {"name": "Periodo 2", "type": "bar", "barMaxWidth": 45, "data": [round(float(v), 2) for v in p2_vals],
             "itemStyle": {"borderRadius": [6, 6, 0, 0]},
             "label": {"show": True, "position": "top", "fontSize": 11, "formatter": lbl_fmt},
             "labelLayout": {"hideOverlap": True}},
        ],
    }
    st_echarts(option, height="430px", key=key)


def render_stacked_total(df: pd.DataFrame, title: str, ylab: str, is_euro: bool, key: str):
    if df.empty:
        return _empty_msg()
    d = df.groupby(["periodo", "referidor"], as_index=False)["valor"].sum()
    d["x"] = d["periodo"].map({1: "Periodo 1", 2: "Periodo 2"})
    piv = d.pivot(index="x", columns="referidor", values="valor").fillna(0)
    cats = [c for c in ["Periodo 1", "Periodo 2"] if c in piv.index]
    piv = piv.reindex(cats)

    tooltip = {"trigger": "axis", "valueFormatter": EURO_JS if is_euro else INT_JS}
    y_axis = {
        "type": "value",
        "splitLine": {"lineStyle": {"type": "dashed", "color": "#E2E8F0"}},
        "axisLabel": {"color": "#64748B", "fontSize": 11, "formatter": AXIS_EURO_JS if is_euro else INT_JS},
    }
    lbl_fmt = EURO_LABEL_JS if is_euro else INT_LABEL_JS

    option = {
        "textStyle": FONT_CFG,
        "color": PALETTE,
        "title": {
            "text": title,
            "subtext": ylab,
            "left": "center",
            "top": 4,
            "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"},
            "subtextStyle": {"fontSize": 11, "color": "#64748B"},
        },
        "tooltip": tooltip,
        "legend": {"top": 52, "type": "plain", "left": "center", "itemGap": 10, "textStyle": {"fontSize": 11}},
        "grid": {"top": 122, "bottom": 30, "left": 20, "right": 20, "containLabel": True},
        "xAxis": {"type": "category", "data": cats, "axisLabel": {"interval": 0, "color": "#475569"}},
        "yAxis": y_axis,
        "series": [
            {"name": str(col), "type": "bar", "stack": "stack1", "barMaxWidth": 90,
             "data": [round(float(v), 2) for v in piv[col].tolist()],
             "label": {"show": True, "position": "inside", "fontSize": 11, "formatter": lbl_fmt},
             "labelLayout": {"hideOverlap": True}}
            for col in piv.columns
        ],
    }
    st_echarts(option, height="490px", key=key)


def render_stacked_clinic_timeline(df: pd.DataFrame, title: str, ylab: str, is_euro: bool, key: str):
    if df.empty:
        return _empty_msg()
    d = df.copy()
    d["x"] = d["periodo"].map({1: "Periodo 1", 2: "Periodo 2"})
    clinics = sorted(d["clinic_name"].unique())
    refs = sorted(d["referidor"].unique())
    cats = ["Periodo 1", "Periodo 2"]

    options = []
    for c in clinics:
        sub = d[d["clinic_name"] == c].groupby(["x", "referidor"], as_index=False)["valor"].sum()
        piv = sub.pivot(index="x", columns="referidor", values="valor").reindex(cats).fillna(0)
        s_list = []
        for r in refs:
            vals = [round(float(v), 2) for v in piv[r].tolist()] if r in piv.columns else [0, 0]
            s_list.append({"data": vals})
        options.append({"series": s_list})

    tooltip = {"trigger": "axis", "valueFormatter": EURO_JS if is_euro else INT_JS}
    y_axis = {
        "type": "value",
        "splitLine": {"lineStyle": {"type": "dashed", "color": "#E2E8F0"}},
        "axisLabel": {"color": "#64748B", "fontSize": 11, "formatter": AXIS_EURO_JS if is_euro else INT_JS},
    }
    lbl_fmt = EURO_LABEL_JS if is_euro else INT_LABEL_JS

    option = {
        "baseOption": {
            "textStyle": FONT_CFG,
            "timeline": _timeline_cfg(clinics),
            "color": PALETTE,
            "title": {
                "text": title,
                "subtext": ylab,
                "left": "center",
                "top": 4,
                "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"},
                "subtextStyle": {"fontSize": 11, "color": "#64748B"},
            },
            "tooltip": tooltip,
            "legend": {"top": 52, "type": "plain", "left": "center", "itemGap": 10, "textStyle": {"fontSize": 11}},
            "grid": {"top": 122, "bottom": 68, "left": 20, "right": 20, "containLabel": True},
            "xAxis": {"type": "category", "data": cats, "axisLabel": {"interval": 0, "color": "#475569"}},
            "yAxis": y_axis,
            "series": [
                {"name": str(r), "type": "bar", "stack": "stack1", "barMaxWidth": 90,
                 "label": {"show": True, "position": "inside", "fontSize": 11, "formatter": lbl_fmt},
                 "labelLayout": {"hideOverlap": True}}
                for r in refs
            ],
        },
        "options": options,
    }
    st_echarts(option, height="490px", key=key)


def render_campaign_chart(df: pd.DataFrame, title: str, key: str):
    if df.empty:
        return _empty_msg()
    d = df.sort_values("Fecha")
    fechas = sorted(d["Fecha"].unique())
    years = sorted(d["Año"].unique())

    series = []
    for y in years:
        sub = d[d["Año"] == y].set_index("Fecha")
        vals = [None if f not in sub.index else int(sub.loc[f, "n"]) for f in fechas]
        series.append({
            "name": str(y), "type": "line", "smooth": 0.25, "showSymbol": False,
            "lineStyle": {"width": 2.2}, "data": vals,
        })

    option = {
        "textStyle": FONT_CFG,
        "color": PALETTE,
        "title": {"text": title, "left": "center", "top": 4, "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"}},
        "tooltip": {"trigger": "axis", "backgroundColor": "rgba(255,255,255,0.96)", "borderColor": "#E2E8F0", "valueFormatter": INT_JS},
        "legend": {"top": 34, "type": "plain", "left": "center", "itemGap": 12},
        "grid": {"top": 80, "bottom": 60, "left": 25, "right": 20, "containLabel": True},
        "xAxis": {"type": "category", "data": fechas},
        "yAxis": {
            "type": "value",
            "splitLine": {"lineStyle": {"type": "dashed", "color": "#E2E8F0"}},
            "axisLabel": {"color": "#64748B", "fontSize": 11, "formatter": INT_JS},
        },
        "dataZoom": [{"height": 20, "bottom": 10}],
        "series": series,
    }
    st_echarts(option, height="430px", key=key)


def render_sankey(df: pd.DataFrame, metric: str, title: str, key: str):
    if df.empty:
        return _empty_msg()

    d = df.copy()
    is_euro = (metric == "amount_total")
    if is_euro:
        d = d[d["amount_total"] > 0]
    if d.empty:
        return _empty_msg()

    top_refs = d.groupby("referidor")[metric].sum().nlargest(6).index.tolist()
    d["ref_grp"] = d["referidor"].where(d["referidor"].isin(top_refs), "OTROS")

    d["n_r"] = "R::" + d["ref_grp"].astype(str)
    d["n_c"] = "C::" + d["clinic_name"].astype(str)
    d["n_t"] = "T::" + d["patient_type"].astype(str)
    d["n_s"] = "S::" + d["convertido"].astype(str)

    e1 = d.groupby(["n_r", "n_c"], as_index=False)[metric].sum().rename(columns={"n_r": "source", "n_c": "target", metric: "value"})
    e2 = d.groupby(["n_c", "n_t"], as_index=False)[metric].sum().rename(columns={"n_c": "source", "n_t": "target", metric: "value"})

    edges = [e1, e2]
    if not is_euro:
        e3 = d.groupby(["n_t", "n_s"], as_index=False)[metric].sum().rename(columns={"n_t": "source", "n_s": "target", metric: "value"})
        edges.append(e3)

    links_df = pd.concat(edges, ignore_index=True)
    links_df = links_df[links_df["value"] > 0]
    if links_df.empty:
        return _empty_msg()

    nodes = sorted(set(links_df["source"]).union(set(links_df["target"])))
    option = {
        "textStyle": FONT_CFG,
        "color": PALETTE,
        "title": {
            "text": title,
            "subtext": "Canal de Captación → Clínica → Tipo de Paciente" + ("" if is_euro else " → Conversión"),
            "left": "center",
            "top": 4,
            "textStyle": {"fontSize": 15, "fontWeight": "600", "color": "#1E293B"},
            "subtextStyle": {"fontSize": 11, "color": "#64748B"},
        },
        "tooltip": {"trigger": "item", "triggerOn": "mousemove", "formatter": SANKEY_TIP_EURO_JS if is_euro else SANKEY_TIP_INT_JS},
        "series": [{
            "type": "sankey",
            "top": 68,
            "bottom": 20,
            "left": 20,
            "right": 110,
            "nodeWidth": 18,
            "nodeGap": 12,
            "emphasis": {"focus": "adjacency"},
            "label": {"formatter": SANKEY_LBL_JS, "fontSize": 11, "color": "#1E293B"},
            "lineStyle": {"color": "gradient", "curveness": 0.5, "opacity": 0.35},
            "data": [{"name": n} for n in nodes],
            "links": [
                {"source": r["source"], "target": r["target"], "value": round(float(r["value"]), 2)}
                for _, r in links_df.iterrows()
            ],
        }],
    }
    st_echarts(option, height="500px", key=key)


def render_channel_bubble(df: pd.DataFrame, title: str, key: str):
    if df.empty:
        return _empty_msg()

    g = df.groupby("referidor", as_index=False).agg(
        primeras=("n_patients", "sum"),
        pagadores=("n_paid", "sum"),
        facturacion=("amount_total", "sum"),
    )
    g = g[g["primeras"] > 0].copy()
    if g.empty:
        return _empty_msg()

    g["ltv"] = g["facturacion"] / g["primeras"]
    g["conv"] = g["pagadores"] / g["primeras"] * 100.0
    max_rev = max(1.0, float(g["facturacion"].max()))

    med_x = round(float(g["primeras"].median()), 1)
    med_y = round(float(g["ltv"].median()), 2)

    pts = [
        [
            int(r["primeras"]),
            round(float(r["ltv"]), 2),
            round(float(r["facturacion"]), 2),
            str(r["referidor"]),
            round(float(r["conv"]), 1),
        ]
        for _, r in g.iterrows()
    ]

    sym_js = JsCode(
        f"function(d){{ return Math.max(16, Math.min(68, Math.sqrt(Number(d[2]) / {max_rev}) * 68)); }}"
    )

    option = {
        "textStyle": FONT_CFG,
        "title": {
            "text": title,
            "subtext": "Eje X: Volumen de Primeras · Eje Y: LTV Medio (€) · Tamaño: Facturación Total",
            "left": "center",
            "top": 4,
            "textStyle": {"fontSize": 15, "fontWeight": "600", "color": "#1E293B"},
            "subtextStyle": {"fontSize": 11, "color": "#64748B"},
        },
        "tooltip": {"trigger": "item", "formatter": BUBBLE_TIP_JS},
        "grid": {"top": 76, "bottom": 38, "left": 30, "right": 35, "containLabel": True},
        "xAxis": {
            "type": "value",
            "name": "Primeras Visitas",
            "nameLocation": "middle",
            "nameGap": 24,
            "splitLine": {"lineStyle": {"type": "dashed", "color": "#E2E8F0"}},
            "axisLabel": {"color": "#64748B", "formatter": INT_JS},
        },
        "yAxis": {
            "type": "value",
            "splitLine": {"lineStyle": {"type": "dashed", "color": "#E2E8F0"}},
            "axisLabel": {"color": "#64748B", "formatter": AXIS_EURO_JS},
        },
        "series": [{
            "type": "scatter",
            "data": pts,
            "symbolSize": sym_js,
            "itemStyle": {"color": "rgba(27, 73, 101, 0.72)", "borderColor": "#1B4965", "borderWidth": 1.5},
            "label": {
                "show": True,
                "position": "top",
                "formatter": JsCode("function(p){ return p.data[3]; }"),
                "fontSize": 10.5,
                "color": "#1E293B",
            },
            "labelLayout": {"hideOverlap": True},
            "markLine": {
                "silent": True,
                "lineStyle": {"type": "dashed", "color": "#94A3B8"},
                "label": {"show": False},
                "data": [{"xAxis": med_x}, {"yAxis": med_y}],
            },
        }],
    }
    st_echarts(option, height="480px", key=key)


def render_new_vs_returning(df: pd.DataFrame, title: str, key: str):
    if df.empty:
        return _empty_msg()
    d = df.copy()
    d["year"] = pd.to_datetime(d["effective_date"]).dt.year
    piv = d.groupby(["year", "tipo_cliente"], as_index=False)["amount"].sum().pivot(
        index="year", columns="tipo_cliente", values="amount"
    ).fillna(0).sort_index()

    nuevos = piv["Nuevos (<=90d)"].tolist() if "Nuevos (<=90d)" in piv.columns else [0.0] * len(piv)
    recurr = piv["Recurrentes (>90d)"].tolist() if "Recurrentes (>90d)" in piv.columns else [0.0] * len(piv)
    pct_rec = [
        round((r / (n + r) * 100.0), 1) if (n + r) > 0 else 0.0
        for n, r in zip(nuevos, recurr)
    ]

    option = {
        "textStyle": FONT_CFG,
        "title": {
            "text": title,
            "subtext": "Ingresos de pacientes nuevos (≤90 días) vs recurrentes (>90 días)",
            "left": "center",
            "top": 4,
            "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"},
            "subtextStyle": {"fontSize": 11, "color": "#64748B"},
        },
        "tooltip": {"trigger": "axis"},
        "legend": {"top": 50, "type": "plain", "left": "center"},
        "grid": {"top": 95, "bottom": 30, "left": 25, "right": 30, "containLabel": True},
        "xAxis": {"type": "category", "data": [str(y) for y in piv.index], "axisLabel": {"interval": 0}},
        "yAxis": [
            {
                "type": "value",
                "splitLine": {"lineStyle": {"type": "dashed", "color": "#E2E8F0"}},
                "axisLabel": {"color": "#64748B", "formatter": AXIS_EURO_JS},
            },
            {
                "type": "value",
                "min": 0,
                "max": 100,
                "splitLine": {"show": False},
                "axisLabel": {"color": "#E76F51", "formatter": "{value}%"},
            },
        ],
        "series": [
            {
                "name": "Nuevos (<=90d)", "type": "bar", "stack": "s1", "barMaxWidth": 42,
                "itemStyle": {"color": "#2A9D8F"},
                "tooltip": {"valueFormatter": EURO_JS},
                "data": [round(float(v), 2) for v in nuevos],
            },
            {
                "name": "Recurrentes (>90d)", "type": "bar", "stack": "s1", "barMaxWidth": 42,
                "itemStyle": {"color": "#1B4965", "borderRadius": [4, 4, 0, 0]},
                "tooltip": {"valueFormatter": EURO_JS},
                "data": [round(float(v), 2) for v in recurr],
            },
            {
                "name": "% Recurrentes", "type": "line", "yAxisIndex": 1, "smooth": 0.25,
                "itemStyle": {"color": "#E76F51"}, "lineStyle": {"width": 2.5, "color": "#E76F51"},
                "tooltip": {"valueFormatter": PCT_JS},
                "data": pct_rec,
            },
        ],
    }
    st_echarts(option, height="450px", key=key)


def render_cohort_ltv_heatmap(df: pd.DataFrame, title: str, key: str):
    if df.empty:
        return _empty_msg()
    d = df.groupby("cohort_year", as_index=False).sum(numeric_only=True).sort_values("cohort_year")
    d = d[d["n_patients"] > 0]
    if d.empty:
        return _empty_msg()

    buckets = [
        ("0-1 Mes", 0, ["rev_0_1m"]),
        ("1-3 Meses", 31, ["rev_0_1m", "rev_1_3m"]),
        ("3-6 Meses", 91, ["rev_0_1m", "rev_1_3m", "rev_3_6m"]),
        ("6-12 Meses", 181, ["rev_0_1m", "rev_1_3m", "rev_3_6m", "rev_6_12m"]),
        (">12 Meses", 366, ["rev_0_1m", "rev_1_3m", "rev_3_6m", "rev_6_12m", "rev_12m_plus"]),
    ]
    today = today_madrid()
    years = sorted(d["cohort_year"].unique())
    years_rev = list(reversed(years))
    d_idx = d.set_index("cohort_year")

    pts = []
    max_ltv = 10.0
    for yi, y in enumerate(years_rev):
        row = d_idx.loc[y]
        n_p = float(row["n_patients"])
        for xi, (_, min_days, cols) in enumerate(buckets):
            if date(int(y), 1, 1) + timedelta(days=min_days) > today:
                continue
            cum_rev = sum(float(row[c]) for c in cols)
            ltv = round(cum_rev / n_p, 2)
            if ltv > max_ltv:
                max_ltv = ltv
            pts.append([xi, yi, ltv])

    tip_js = JsCode(r"""
    function(p){
      var parts = Number(p.value[2]).toFixed(2).split('.');
      parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, '.');
      return '<b>Cohorte ' + p.name + '</b><br/>LTV Acumulado / Paciente: ' + parts[0] + ',' + parts[1] + ' €';
    }
    """)
    lbl_js = JsCode(r"""
    function(p){
      var parts = Number(p.value[2]).toFixed(0).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
      return parts + ' €';
    }
    """)

    option = {
        "textStyle": FONT_CFG,
        "title": {
            "text": title,
            "subtext": "Valor acumulado generado por cada paciente nuevo según su año de entrada (€)",
            "left": "center",
            "top": 4,
            "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"},
            "subtextStyle": {"fontSize": 11, "color": "#64748B"},
        },
        "tooltip": {"position": "top", "formatter": tip_js},
        "grid": {"top": 68, "bottom": 62, "left": 25, "right": 25, "containLabel": True},
        "xAxis": {"type": "category", "data": [b[0] for b in buckets], "splitArea": {"show": True}},
        "yAxis": {"type": "category", "data": [str(y) for y in years_rev], "splitArea": {"show": True}},
        "visualMap": {
            "min": 0,
            "max": math.ceil(max_ltv),
            "calculable": True,
            "orient": "horizontal",
            "left": "center",
            "bottom": 8,
            "itemWidth": 14,
            "itemHeight": 200,
            "formatter": AXIS_EURO_JS,
            "inRange": {"color": ["#F8FAFC", "#A7F3D0", "#34D399", "#0D9488", "#1B4965"]},
        },
        "series": [{
            "name": "LTV",
            "type": "heatmap",
            "data": pts,
            "label": {"show": True, "fontSize": 11, "color": "#0F172A", "formatter": lbl_js},
        }],
    }
    st_echarts(option, height="450px", key=key)


def render_cohort_conversion(df: pd.DataFrame, title: str, key: str):
    if df.empty:
        return _empty_msg()
    d = df.groupby("cohort_year", as_index=False).sum(numeric_only=True).sort_values("cohort_year")
    d = d[d["n_patients"] > 0]
    if d.empty:
        return _empty_msg()

    conv_pct = [round(float(r["n_paid"]) / float(r["n_patients"]) * 100.0, 1) for _, r in d.iterrows()]
    ticket_pagador = [
        round(float(r["rev_total"]) / float(r["n_paid"]), 2) if r["n_paid"] > 0 else 0.0
        for _, r in d.iterrows()
    ]

    option = {
        "textStyle": FONT_CFG,
        "title": {
            "text": title,
            "subtext": "Porcentaje de primeras visitas que realizan al menos 1 pago y su gasto medio",
            "left": "center",
            "top": 4,
            "textStyle": {"fontSize": 14, "fontWeight": "600", "color": "#1E293B"},
            "subtextStyle": {"fontSize": 11, "color": "#64748B"},
        },
        "tooltip": {"trigger": "axis"},
        "legend": {"top": 50, "type": "plain", "left": "center"},
        "grid": {"top": 95, "bottom": 30, "left": 25, "right": 30, "containLabel": True},
        "xAxis": {"type": "category", "data": [str(y) for y in d["cohort_year"]], "axisLabel": {"interval": 0}},
        "yAxis": [
            {
                "type": "value", "min": 0, "max": 100,
                "splitLine": {"lineStyle": {"type": "dashed", "color": "#E2E8F0"}},
                "axisLabel": {"color": "#2A9D8F", "formatter": "{value}%"},
            },
            {
                "type": "value",
                "splitLine": {"show": False},
                "axisLabel": {"color": "#1B4965", "formatter": AXIS_EURO_JS},
            },
        ],
        "series": [
            {
                "name": "Conversión a Pago (%)", "type": "bar", "barMaxWidth": 38,
                "itemStyle": {"color": "#2A9D8F", "borderRadius": [6, 6, 0, 0]},
                "tooltip": {"valueFormatter": PCT_JS},
                "label": {"show": True, "position": "top", "fontSize": 10.5, "formatter": JsCode("function(p){ return Number(p.value).toFixed(1).replace('.', ',') + '%'; }")},
                "data": conv_pct,
            },
            {
                "name": "Ticket Medio Pagador (€)", "type": "line", "yAxisIndex": 1, "smooth": 0.25,
                "itemStyle": {"color": "#1B4965"}, "lineStyle": {"width": 2.6, "color": "#1B4965"},
                "tooltip": {"valueFormatter": EURO_JS},
                "data": ticket_pagador,
            },
        ],
    }
    st_echarts(option, height="450px", key=key)