# -*- coding: utf-8 -*-
"""
Created on Thu Dec 17 16:47:00 2026

@author: Haoli
"""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import gzip
import json
import os
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request

import streamlit as st
import streamlit.components.v1 as components
from stripe import StripeClient, StripeError

# Autor: Hao Li
BASE_DIR = Path(__file__).resolve().parent if "__file__" in globals() else Path.cwd()
LOCAL_CACHE_DIR = BASE_DIR / ".cache"

INACTIVE_SUB_LABEL = "Suscripción No Activo"
ONE_TIME_PAY_LABEL = "Sin suscripción (Pago único)"

ZERO_DECIMAL_CURRENCIES = {
    "bif", "clp", "djf", "gnf", "jpy", "kmf", "krw", "mga",
    "pyg", "rwf", "ugx", "vnd", "vuv", "xaf", "xof", "xpf",
}

EVENT_LOOKBACK_LIMIT = 29 * 86400  # 29 天安全窗口（Stripe Events API 保留 30 天）
SYNC_EVENT_TYPES = [
    "customer.created", "customer.updated", "customer.deleted",
    "product.created", "product.updated", "product.deleted",
    "price.created", "price.updated", "price.deleted",
    "customer.subscription.created", "customer.subscription.updated", "customer.subscription.deleted",
    "invoice.paid",
    "charge.succeeded", "charge.refunded", "charge.updated",
]


def get_secret(key: str, default: str = "") -> str:
    """读取 Streamlit Secrets（优先）或环境变量"""
    try:
        val = str(st.secrets.get(key, "")).strip()
        if val:
            return val
    except Exception:
        pass
    return os.getenv(key, default).strip()


# ======================== 持久化存储层（Supabase Storage + 本地兜底） ========================

def _sb_headers(key: str) -> dict:
    """自动兼容新版 sb_secret_ 密钥与旧版 JWT 密钥"""
    k = key.strip()
    h = {"apikey": k}
    if not k.startswith("sb_"):
        h["Authorization"] = f"Bearer {k}"
    return h


def _get_storage_config() -> dict:
    supa_url = get_secret("SUPABASE_URL").rstrip("/")
    supa_key = get_secret("SUPABASE_KEY")
    bucket = get_secret("STRIPE_SUPABASE_BUCKET", "stripe-cache") or "stripe-cache"
    filename = get_secret("SNAPSHOT_FILE", "sdb_pdb_snapshot_v1.json.gz") or "sdb_pdb_snapshot_v1.json.gz"
    return {
        "has_supabase": bool(supa_url and supa_key),
        "url": supa_url,
        "key": supa_key,
        "bucket": bucket,
        "filename": filename,
        "local_path": LOCAL_CACHE_DIR / filename,
    }


def _ensure_supabase_bucket(cfg: dict):
    """Si el bucket no existe, intenta crearlo como bucket privado"""
    check_url = f"{cfg['url']}/storage/v1/bucket/{urllib.parse.quote(cfg['bucket'])}"
    headers = _sb_headers(cfg["key"])
    try:
        req = urllib.request.Request(check_url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=8):
            return
    except urllib.error.HTTPError as e:
        if e.code not in (400, 404):
            return
    except Exception:
        return

    create_url = f"{cfg['url']}/storage/v1/bucket"
    payload = json.dumps({"id": cfg["bucket"], "name": cfg["bucket"], "public": False}).encode("utf-8")
    req_c = urllib.request.Request(
        create_url,
        data=payload,
        headers={**headers, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req_c, timeout=8):
            pass
    except Exception:
        pass


def _load_persisted_store() -> tuple[dict | None, str]:
    """Carga el snapshot comprimido desde Supabase Storage (preferido) o disco local."""
    cfg = _get_storage_config()

    if cfg["has_supabase"]:
        obj_url = (
            f"{cfg['url']}/storage/v1/object/"
            f"{urllib.parse.quote(cfg['bucket'])}/{urllib.parse.quote(cfg['filename'])}"
        )
        headers = _sb_headers(cfg["key"])
        try:
            req = urllib.request.Request(obj_url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw_bytes = resp.read()
                data = json.loads(gzip.decompress(raw_bytes).decode("utf-8"))
                return data, "Supabase Cloud"
        except urllib.error.HTTPError as e:
            if e.code not in (400, 404):
                pass
        except Exception:
            pass

    if cfg["local_path"].is_file():
        try:
            raw_bytes = cfg["local_path"].read_bytes()
            data = json.loads(gzip.decompress(raw_bytes).decode("utf-8"))
            mode = "Supabase Cloud (pendiente subir)" if cfg["has_supabase"] else "Local"
            return data, mode
        except Exception:
            pass

    return None, ("Supabase Cloud" if cfg["has_supabase"] else "Local")


def _save_persisted_store(store: dict) -> str:
    """Guarda el snapshot comprimido en disco local y en Supabase Storage."""
    cfg = _get_storage_config()
    gz_bytes = gzip.compress(json.dumps(store, ensure_ascii=False).encode("utf-8"), compresslevel=6)

    try:
        LOCAL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cfg["local_path"].write_bytes(gz_bytes)
    except Exception:
        pass

    if cfg["has_supabase"]:
        _ensure_supabase_bucket(cfg)
        obj_url = (
            f"{cfg['url']}/storage/v1/object/"
            f"{urllib.parse.quote(cfg['bucket'])}/{urllib.parse.quote(cfg['filename'])}"
        )
        base_headers = {
            **_sb_headers(cfg["key"]),
            "Content-Type": "application/gzip",
        }
        try:
            req = urllib.request.Request(
                obj_url,
                data=gz_bytes,
                headers={**base_headers, "x-upsert": "true"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=20):
                return "Supabase Cloud"
        except urllib.error.HTTPError:
            try:
                req_put = urllib.request.Request(obj_url, data=gz_bytes, headers=base_headers, method="PUT")
                with urllib.request.urlopen(req_put, timeout=20):
                    return "Supabase Cloud"
            except Exception:
                return "Local (error al subir a Supabase)"
        except Exception:
            return "Local (error al subir a Supabase)"

    return "Local"


def _delete_persisted_store():
    """Elimina el snapshot persistido para forzar reconstrucción total"""
    cfg = _get_storage_config()
    try:
        if cfg["local_path"].is_file():
            cfg["local_path"].unlink()
    except Exception:
        pass

    if cfg["has_supabase"]:
        obj_url = (
            f"{cfg['url']}/storage/v1/object/"
            f"{urllib.parse.quote(cfg['bucket'])}/{urllib.parse.quote(cfg['filename'])}"
        )
        headers = _sb_headers(cfg["key"])
        try:
            req = urllib.request.Request(obj_url, headers=headers, method="DELETE")
            with urllib.request.urlopen(req, timeout=10):
                pass
        except Exception:
            pass


# ======================== Utilidades Stripe y transformación ========================

def get_tz(tz_mode: str):
    if tz_mode == "utc":
        return timezone.utc
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Europe/Madrid")
    except Exception:
        return timezone.utc


def ts_to_dt(ts: int, tz_obj) -> datetime:
    return datetime.fromtimestamp(ts, tz=tz_obj) if tz_obj is not None else datetime.fromtimestamp(ts)


def parse_date_ts(date_str: str, is_end: bool, tz_obj) -> int:
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    if is_end:
        dt = dt.replace(hour=23, minute=59, second=59)
    if tz_obj is not None:
        dt = dt.replace(tzinfo=tz_obj)
    return int(dt.timestamp())


def to_plain_dict(obj) -> dict:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "to_dict_recursive"):
        return obj.to_dict_recursive()
    if hasattr(obj, "to_dict"):
        return obj.to_dict()
    return dict(obj)


def format_stripe_amount(amount_in_minor: int, currency: str) -> float:
    if currency.lower() in ZERO_DECIMAL_CURRENCIES:
        return float(amount_in_minor)
    return round(amount_in_minor / 100.0, 2)


def build_label(prod_name: str, nickname: str) -> str:
    prod_name = (prod_name or "").strip()
    nickname = (nickname or "").strip()
    if prod_name and nickname and nickname.lower() != prod_name.lower():
        return f"{prod_name} ({nickname})"
    return prod_name or nickname


def _minimize_sub(sub_d: dict) -> dict:
    sub_cust_ref = sub_d.get("customer")
    sub_cust = sub_cust_ref.get("id") if isinstance(sub_cust_ref, dict) else sub_cust_ref
    items = []
    for item in (sub_d.get("items") or {}).get("data") or []:
        price = item.get("price") or item.get("plan") or {}
        prod_ref = price.get("product")
        if isinstance(prod_ref, dict):
            prod_id = prod_ref.get("id")
            prod_name = (prod_ref.get("name") or "").strip()
        else:
            prod_id = prod_ref
            prod_name = ""
        items.append({
            "price_id": price.get("id"),
            "prod_id": prod_id,
            "prod_name": prod_name,
            "nickname": (price.get("nickname") or "").strip(),
        })
    return {
        "id": sub_d.get("id", ""),
        "customer": sub_cust,
        "status": sub_d.get("status", ""),
        "created": sub_d.get("created", 0),
        "description": (sub_d.get("description") or "").strip(),
        "items": items,
    }


def _minimize_invoice(inv_d: dict, client=None, has_inv_payments_api: bool = False) -> dict | None:
    inv_id = inv_d.get("id")
    if not inv_id:
        return None
    inv_cust_ref = inv_d.get("customer")
    inv_cust = inv_cust_ref.get("id") if isinstance(inv_cust_ref, dict) else inv_cust_ref

    parent_inv = inv_d.get("parent") or {}
    sub_details = parent_inv.get("subscription_details") or {}
    inv_sub_id = inv_d.get("subscription") or sub_details.get("subscription")

    has_sub_line = bool(inv_sub_id)
    min_lines = []
    for line in (inv_d.get("lines") or {}).get("data") or []:
        line_parent = line.get("parent") or {}
        sub_item_details = line_parent.get("subscription_item_details") or {}
        line_sub_id = line.get("subscription") or sub_item_details.get("subscription")
        if line_sub_id:
            has_sub_line = True

        pricing = line.get("pricing") or {}
        price_details = pricing.get("price_details") or {}
        price_obj = line.get("price") or line.get("plan") or {}

        if isinstance(price_details.get("price"), dict):
            p_obj = price_details["price"]
            price_id = p_obj.get("id")
            prod_ref = p_obj.get("product")
            nickname = p_obj.get("nickname") or ""
        elif isinstance(price_obj, dict) and price_obj:
            price_id = price_obj.get("id")
            prod_ref = price_obj.get("product")
            nickname = price_obj.get("nickname") or ""
        else:
            price_id = price_details.get("price")
            prod_ref = price_details.get("product")
            nickname = ""

        if isinstance(prod_ref, dict):
            prod_id = prod_ref.get("id")
            prod_name = prod_ref.get("name") or ""
        else:
            prod_id = prod_ref
            prod_name = ""

        min_lines.append({
            "price_id": price_id,
            "prod_id": prod_id,
            "prod_name": prod_name,
            "nickname": nickname,
            "desc": (line.get("description") or "").strip(),
            "amt": int(line.get("amount") or 0),
        })

    ch_ref = inv_d.get("charge")
    ch_id = (ch_ref.get("id") if isinstance(ch_ref, dict) else ch_ref) if ch_ref else None
    pi_ref = inv_d.get("payment_intent")
    pi_id = (pi_ref.get("id") if isinstance(pi_ref, dict) else pi_ref) if pi_ref else None

    payments_obj = inv_d.get("payments") or {}
    ip_items = list(payments_obj.get("data") or [])
    if payments_obj.get("has_more") and client is not None and has_inv_payments_api:
        try:
            ip_items = [
                to_plain_dict(ip_obj)
                for ip_obj in client.v1.invoice_payments.list(
                    params={"invoice": inv_id, "limit": 100}
                ).auto_paging_iter()
            ]
        except StripeError:
            pass

    pay_links = []
    for ip in ip_items:
        ip_status = ip.get("status")
        if ip_status and ip_status != "paid":
            continue
        payment_obj = ip.get("payment") or {}
        p_pi = payment_obj.get("payment_intent")
        p_pi_id = p_pi.get("id") if isinstance(p_pi, dict) else p_pi
        p_ch = payment_obj.get("charge")
        p_ch_id = p_ch.get("id") if isinstance(p_ch, dict) else p_ch
        if p_pi_id or p_ch_id:
            pay_links.append([p_pi_id, p_ch_id])

    return {
        "id": inv_id,
        "customer": inv_cust,
        "has_sub_line": has_sub_line,
        "lines": min_lines,
        "charge": ch_id,
        "pi": pi_id,
        "pay_links": pay_links,
    }


def _minimize_charge(ch_d: dict) -> dict | None:
    if not ch_d.get("paid") or ch_d.get("status") != "succeeded" or not ch_d.get("customer"):
        return None
    cust_ref = ch_d.get("customer")
    cust_id = cust_ref.get("id") if isinstance(cust_ref, dict) else cust_ref
    inv_ref = ch_d.get("invoice")
    inv_id = (inv_ref.get("id") if isinstance(inv_ref, dict) else inv_ref) if inv_ref else None
    pi_ref = ch_d.get("payment_intent")
    pi_id = (pi_ref.get("id") if isinstance(pi_ref, dict) else pi_ref) if pi_ref else None
    return {
        "id": ch_d["id"],
        "customer_id": cust_id,
        "created": ch_d.get("created", 0),
        "currency": (ch_d.get("currency") or "eur").upper(),
        "amount": ch_d.get("amount", 0),
        "amount_refunded": ch_d.get("amount_refunded") or 0,
        "refunded": bool(ch_d.get("refunded")),
        "invoice_id": inv_id,
        "pi_id": pi_id,
    }


def resolve_customer_sub_label(
    subs: list[dict],
    fallback: str = INACTIVE_SUB_LABEL,
    exclude_incomplete: bool = True,
) -> str:
    if not subs:
        return fallback
    active_subs = [s for s in subs if s["status"] in ("active", "trialing", "past_due", "paused")]
    valid_subs = [s for s in subs if s["status"] not in ("incomplete", "incomplete_expired")]
    if exclude_incomplete:
        target_subs = active_subs if active_subs else valid_subs
    else:
        non_expired = [s for s in subs if s["status"] != "incomplete_expired"]
        target_subs = active_subs if active_subs else (valid_subs if valid_subs else non_expired)

    if not target_subs:
        return fallback

    unique_names = []
    for s in sorted(target_subs, key=lambda x: x["created"], reverse=True):
        for n in s["names"]:
            if n not in unique_names:
                unique_names.append(n)
    return " + ".join(unique_names) if unique_names else fallback


# ======================== Descarga completa y sincronización incremental 30d ========================

def _fetch_customers_dict(api_key: str) -> tuple[dict, dict]:
    client = StripeClient(api_key)
    customers = {}
    no_coord = {}
    for cust in client.v1.customers.list(params={"limit": 100}).auto_paging_iter():
        raw_desc = cust.description.strip() if cust.description else ""
        if not raw_desc:
            no_coord[cust.id] = cust.created
            continue
        customers[cust.id] = {
            "id": cust.id,
            "name": cust.name if cust.name else "Sin nombre",
            "email": cust.email if cust.email else "",
            "coordinator": " ".join(raw_desc.split()),
            "created": cust.created,
        }
    return customers, no_coord


def _fetch_products_dict(api_key: str) -> dict:
    client = StripeClient(api_key)
    return {
        prod.id: prod.name.strip()
        for prod in client.v1.products.list(params={"limit": 100}).auto_paging_iter()
        if prod.name
    }


def _fetch_prices_dict(api_key: str) -> dict:
    client = StripeClient(api_key)
    prices = {}
    for pr in client.v1.prices.list(params={"limit": 100}).auto_paging_iter():
        prod_ref = pr.product if isinstance(pr.product, str) else getattr(pr.product, "id", None)
        prices[pr.id] = [prod_ref, (pr.nickname or "").strip()]
    return prices


def _fetch_subs_dict(api_key: str) -> dict:
    client = StripeClient(api_key)
    subs = {}
    for sub in client.v1.subscriptions.list(params={"limit": 100, "status": "all"}).auto_paging_iter():
        ms = _minimize_sub(to_plain_dict(sub))
        subs[ms["id"]] = ms
    return subs


def _fetch_invoices_dict(api_key: str) -> dict:
    client = StripeClient(api_key)
    inv_params = {"limit": 100, "status": "paid", "expand": ["data.payments"]}
    try:
        inv_iter = list(client.v1.invoices.list(params=inv_params).auto_paging_iter())
    except StripeError as exp_err:
        if "expand" in str(exp_err).lower() or "payments" in str(exp_err).lower():
            inv_params.pop("expand", None)
            inv_iter = list(client.v1.invoices.list(params=inv_params).auto_paging_iter())
        else:
            raise
    has_ip = hasattr(client.v1, "invoice_payments")
    invoices = {}
    for inv in inv_iter:
        mi = _minimize_invoice(to_plain_dict(inv), client=client, has_inv_payments_api=has_ip)
        if mi:
            invoices[mi["id"]] = mi
    return invoices


def _fetch_charges_dict(api_key: str) -> dict:
    client = StripeClient(api_key)
    charges = {}
    for charge in client.v1.charges.list(params={"limit": 100}).auto_paging_iter():
        mc = _minimize_charge(to_plain_dict(charge))
        if mc:
            charges[mc["id"]] = mc
    return charges


def _retrieve_single_invoice(api_key: str, inv_id: str) -> dict | None:
    client = StripeClient(api_key)
    has_ip = hasattr(client.v1, "invoice_payments")
    try:
        inv_obj = client.v1.invoices.retrieve(inv_id, params={"expand": ["payments"]})
    except StripeError as exp_err:
        if "expand" in str(exp_err).lower() or "payments" in str(exp_err).lower():
            inv_obj = client.v1.invoices.retrieve(inv_id)
        else:
            return None
    return _minimize_invoice(to_plain_dict(inv_obj), client=client, has_inv_payments_api=has_ip)


def _full_fetch_account_store(account_name: str, api_key: str) -> dict:
    sync_ts = int(time.time())
    with ThreadPoolExecutor(max_workers=6) as ex:
        f_cust = ex.submit(_fetch_customers_dict, api_key)
        f_prod = ex.submit(_fetch_products_dict, api_key)
        f_price = ex.submit(_fetch_prices_dict, api_key)
        f_sub = ex.submit(_fetch_subs_dict, api_key)
        f_inv = ex.submit(_fetch_invoices_dict, api_key)
        f_chg = ex.submit(_fetch_charges_dict, api_key)

        customers, no_coord = f_cust.result()
        products = f_prod.result()
        prices = f_price.result()
        subscriptions = f_sub.result()
        invoices = f_inv.result()
        charges = f_chg.result()

    return {
        "account": account_name,
        "last_sync_ts": sync_ts,
        "customers": customers,
        "no_coord": no_coord,
        "products": products,
        "prices": prices,
        "subscriptions": subscriptions,
        "invoices": invoices,
        "charges": charges,
    }


def _delta_sync_account_store(account_name: str, api_key: str, acc_store: dict) -> tuple[dict, int, str]:
    """Sincroniza solo los cambios de los últimos <= 29 días usando Stripe Events API"""
    now_ts = int(time.time())
    last_sync_ts = int(acc_store.get("last_sync_ts") or 0)

    if not last_sync_ts or (now_ts - last_sync_ts) > EVENT_LOOKBACK_LIMIT:
        return _full_fetch_account_store(account_name, api_key), 0, "full"

    client = StripeClient(api_key)
    query_gt = max(0, last_sync_ts - 300)

    try:
        events = list(
            client.v1.events.list(
                params={
                    "created": {"gt": query_gt},
                    "types": SYNC_EVENT_TYPES,
                    "limit": 100,
                }
            ).auto_paging_iter()
        )
    except StripeError:
        return _full_fetch_account_store(account_name, api_key), 0, "full"

    if not events:
        acc_store["last_sync_ts"] = now_ts
        return acc_store, 0, "incremental"

    customers = acc_store.setdefault("customers", {})
    no_coord = acc_store.setdefault("no_coord", {})
    products = acc_store.setdefault("products", {})
    prices = acc_store.setdefault("prices", {})
    subscriptions = acc_store.setdefault("subscriptions", {})
    invoices = acc_store.setdefault("invoices", {})
    charges = acc_store.setdefault("charges", {})

    paid_inv_ids = []
    seen_inv_ids = set()

    for evt in reversed(events):
        evt_d = to_plain_dict(evt)
        etype = evt_d.get("type", "")
        obj = (evt_d.get("data") or {}).get("object") or {}
        oid = obj.get("id")
        if not oid:
            continue

        if etype.startswith("customer.subscription."):
            subscriptions[oid] = _minimize_sub(obj)
        elif etype.startswith("customer."):
            if etype == "customer.deleted" or obj.get("deleted"):
                customers.pop(oid, None)
                no_coord.pop(oid, None)
            else:
                raw_desc = (obj.get("description") or "").strip()
                if not raw_desc:
                    customers.pop(oid, None)
                    no_coord[oid] = obj.get("created", 0)
                else:
                    no_coord.pop(oid, None)
                    customers[oid] = {
                        "id": oid,
                        "name": obj.get("name") or "Sin nombre",
                        "email": obj.get("email") or "",
                        "coordinator": " ".join(raw_desc.split()),
                        "created": obj.get("created", 0),
                    }
        elif etype.startswith("product."):
            if etype == "product.deleted" or obj.get("deleted"):
                products.pop(oid, None)
            elif obj.get("name"):
                products[oid] = obj["name"].strip()
        elif etype.startswith("price."):
            if etype == "price.deleted" or obj.get("deleted"):
                prices.pop(oid, None)
            else:
                prod_ref = obj.get("product")
                if isinstance(prod_ref, dict):
                    prod_ref = prod_ref.get("id")
                prices[oid] = [prod_ref, (obj.get("nickname") or "").strip()]
        elif etype == "invoice.paid":
            if oid not in seen_inv_ids:
                seen_inv_ids.add(oid)
                paid_inv_ids.append(oid)
            mi = _minimize_invoice(obj)
            if mi:
                invoices[oid] = mi
        elif etype.startswith("charge."):
            mc = _minimize_charge(obj)
            if mc:
                charges[oid] = mc

    if paid_inv_ids:
        with ThreadPoolExecutor(max_workers=4) as ex:
            inv_futs = [ex.submit(_retrieve_single_invoice, api_key, iid) for iid in paid_inv_ids]
            for fut in inv_futs:
                mi = fut.result()
                if mi:
                    invoices[mi["id"]] = mi

    acc_store["last_sync_ts"] = now_ts
    return acc_store, len(events), "incremental"


def _compile_account_snapshot(acc_store: dict, api_key: str) -> dict:
    """Compila diccionarios crudos por ID en la estructura optimizada para filtrado por fecha"""
    account_name = acc_store["account"]
    customers = acc_store["customers"]
    no_coord_ts = list(acc_store["no_coord"].values())
    product_names = acc_store["products"]
    raw_prices = acc_store["prices"]

    price_labels = {}
    for pr_id, (prod_ref, nickname) in raw_prices.items():
        lbl = build_label(product_names.get(prod_ref, ""), nickname)
        if lbl:
            price_labels[pr_id] = lbl

    customer_subs = defaultdict(list)
    raw_sub_events = []

    for sub_d in acc_store["subscriptions"].values():
        sub_cust = sub_d.get("customer")
        if not sub_cust or sub_cust not in customers:
            continue

        unique_item_names = []
        for item in sub_d.get("items") or []:
            price_id = item.get("price_id")
            prod_name = item.get("prod_name") or product_names.get(item.get("prod_id"), "")
            nickname = item.get("nickname") or ""
            if price_id and price_id in price_labels:
                label = price_labels[price_id]
            else:
                label = build_label(prod_name, nickname)

            if not label:
                sub_desc = sub_d.get("description") or ""
                label = sub_desc if sub_desc else "Suscripción sin nombre"

            if label not in unique_item_names:
                unique_item_names.append(label)

        if not unique_item_names:
            sub_desc = sub_d.get("description") or ""
            unique_item_names.append(sub_desc if sub_desc else "Suscripción sin nombre")

        sub_status = sub_d.get("status", "")
        sub_created = sub_d.get("created", 0)

        customer_subs[sub_cust].append({
            "status": sub_status,
            "created": sub_created,
            "names": unique_item_names,
        })

        if sub_status == "incomplete_expired":
            continue

        raw_sub_events.append({
            "sub_id": sub_d.get("id", ""),
            "customer_id": sub_cust,
            "subscription": " + ".join(unique_item_names),
            "status": sub_status,
            "sub_created": sub_created,
        })

    inv_to_info = {}
    charge_to_inv = {}
    pi_to_inv = {}

    for inv_id, inv_d in acc_store["invoices"].items():
        inv_cust = inv_d.get("customer")
        if not inv_cust or inv_cust not in customers:
            continue

        line_entries = []
        for ln in inv_d.get("lines") or []:
            price_id = ln.get("price_id")
            prod_name = ln.get("prod_name") or product_names.get(ln.get("prod_id"), "")
            nickname = ln.get("nickname") or ""
            if price_id and price_id in price_labels:
                label = price_labels[price_id]
            else:
                label = build_label(prod_name, nickname)
                if not label:
                    label = ln.get("desc") or "Suscripción sin nombre"
            line_entries.append((label, int(ln.get("amt") or 0)))

        inv_to_info[inv_id] = (bool(inv_d.get("has_sub_line")), line_entries)

        if inv_d.get("charge"):
            charge_to_inv[inv_d["charge"]] = inv_id
        if inv_d.get("pi"):
            pi_to_inv[inv_d["pi"]] = inv_id
        for p_pi_id, p_ch_id in inv_d.get("pay_links") or []:
            if p_pi_id:
                pi_to_inv[p_pi_id] = inv_id
            if p_ch_id:
                charge_to_inv[p_ch_id] = inv_id

    valid_charges = []
    missed_inv_cache = set()

    for ch in acc_store["charges"].values():
        if ch["customer_id"] not in customers:
            continue
        inv_id = (
            ch.get("invoice_id")
            or charge_to_inv.get(ch["id"])
            or (pi_to_inv.get(ch["pi_id"]) if ch.get("pi_id") else None)
        )

        if inv_id and inv_id not in inv_to_info and inv_id not in missed_inv_cache:
            mi = _retrieve_single_invoice(api_key, inv_id)
            if mi:
                acc_store["invoices"][inv_id] = mi
                line_entries = []
                for ln in mi.get("lines") or []:
                    price_id = ln.get("price_id")
                    prod_name = ln.get("prod_name") or product_names.get(ln.get("prod_id"), "")
                    label = (
                        price_labels.get(price_id)
                        or build_label(prod_name, ln.get("nickname") or "")
                        or ln.get("desc")
                        or "Suscripción sin nombre"
                    )
                    line_entries.append((label, int(ln.get("amt") or 0)))
                inv_to_info[inv_id] = (bool(mi.get("has_sub_line")), line_entries)
            else:
                missed_inv_cache.add(inv_id)

        valid_charges.append({
            "id": ch["id"],
            "customer_id": ch["customer_id"],
            "created": ch["created"],
            "currency": ch["currency"],
            "amount": ch["amount"],
            "amount_refunded": ch["amount_refunded"],
            "refunded": ch["refunded"],
            "inv_id": inv_id,
        })

    return {
        "account": account_name,
        "customers": customers,
        "no_coord_ts": no_coord_ts,
        "customer_subs": dict(customer_subs),
        "sub_events": raw_sub_events,
        "inv_to_info": inv_to_info,
        "charges": valid_charges,
    }


@st.cache_data(ttl=1800, show_spinner=False)
def load_or_sync_raw_snapshots(sdb_key: str, pdb_key: str) -> tuple[list[dict], list[str], dict]:
    accounts = []
    if sdb_key:
        accounts.append({"name": "SDB", "api_key": sdb_key})
    if pdb_key:
        accounts.append({"name": "PDB", "api_key": pdb_key})

    if not accounts:
        raise ValueError("No se encontraron claves de Stripe (SDB_API_KEY / PDB_API_KEY) en Secrets.")

    persisted, storage_mode = _load_persisted_store()
    stored_accounts = (persisted or {}).get("accounts") or {}

    updated_accounts = {}
    total_events = 0
    sync_modes = []
    need_save = persisted is None

    try:
        with ThreadPoolExecutor(max_workers=len(accounts)) as ex:
            futures = {}
            for acc in accounts:
                name = acc["name"]
                key = acc["api_key"]
                if name in stored_accounts:
                    futures[name] = (
                        key,
                        ex.submit(_delta_sync_account_store, name, key, stored_accounts[name]),
                    )
                else:
                    need_save = True
                    futures[name] = (
                        key,
                        ex.submit(lambda n=name, k=key: (_full_fetch_account_store(n, k), 0, "full")),
                    )

            compiled_snapshots = []
            for acc in accounts:
                name = acc["name"]
                key, fut = futures[name]
                try:
                    acc_store, evt_cnt, mode = fut.result()
                except StripeError as e:
                    raise RuntimeError(f"[{name}] Error de Stripe: {e.user_message or str(e)}")

                updated_accounts[name] = acc_store
                total_events += evt_cnt
                sync_modes.append(mode)
                if evt_cnt > 0 or mode == "full":
                    need_save = True
                compiled_snapshots.append(_compile_account_snapshot(acc_store, key))
    except StripeError as e:
        raise RuntimeError(f"Error de Stripe: {e.user_message or str(e)}")

    if need_save:
        storage_mode = _save_persisted_store({"version": 1, "accounts": updated_accounts})

    synced_at = datetime.now(get_tz("madrid")).strftime("%H:%M:%S")
    is_full = "full" in sync_modes
    sync_label = "Snapshot completo" if is_full else f"Sync incremental (+{total_events} eventos)"

    meta = {
        "synced_at": synced_at,
        "sync_label": sync_label,
        "storage_mode": storage_mode,
    }
    return compiled_snapshots, [a["name"] for a in accounts], meta


def build_dashboard_dataset(
    snapshots: list[dict],
    start_date_str: str,
    end_date_str: str,
    only_payments_in_range: bool,
    deduct_refunds: bool,
    exclude_fully_refunded: bool,
    exclude_incomplete_subs: bool,
    tz_mode: str,
) -> tuple[list, list, list, int]:
    """Filtra y calcula en memoria (<50 ms) a partir de la instantánea compilada"""
    tz_obj = get_tz(tz_mode)
    start_ts = parse_date_ts(start_date_str, is_end=False, tz_obj=tz_obj) if start_date_str else None
    end_ts = parse_date_ts(end_date_str, is_end=True, tz_obj=tz_obj) if end_date_str else None

    if start_ts is not None and end_ts is not None and start_ts > end_ts:
        raise ValueError("La fecha de inicio no puede ser posterior a la fecha de fin.")

    all_patients = []
    all_sub_events = []
    all_payment_events = []
    total_skipped = 0

    for snap in snapshots:
        account_name = snap["account"]
        customers = snap["customers"]
        customer_subs = snap["customer_subs"]
        inv_to_info = snap["inv_to_info"]

        for ts in snap["no_coord_ts"]:
            if (start_ts is None or ts >= start_ts) and (end_ts is None or ts <= end_ts):
                total_skipped += 1

        range_customers = {
            cid: c
            for cid, c in customers.items()
            if (start_ts is None or c["created"] >= start_ts) and (end_ts is None or c["created"] <= end_ts)
        }

        for s in snap["sub_events"]:
            cid = s["customer_id"]
            if cid not in range_customers:
                continue
            if exclude_incomplete_subs and s["status"] == "incomplete":
                continue

            cust_obj = range_customers[cid]
            reg_dt = ts_to_dt(cust_obj["created"], tz_obj)
            sub_dt = ts_to_dt(s["sub_created"], tz_obj)

            all_sub_events.append({
                "account": account_name,
                "sub_id": s["sub_id"],
                "customer_id": cid,
                "customer_name": cust_obj["name"],
                "email": cust_obj["email"],
                "coordinator": cust_obj["coordinator"],
                "subscription": s["subscription"],
                "status": s["status"],
                "created_ts": cust_obj["created"],
                "created_str": reg_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "sub_created_str": sub_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "year": reg_dt.strftime("%Y"),
                "month": reg_dt.strftime("%m"),
                "year_month": reg_dt.strftime("%Y-%m"),
            })

        payment_stats = defaultdict(lambda: {"count": 0, "amount_by_currency": defaultdict(float)})
        owned_sub_cache = {}

        for ch in snap["charges"]:
            if exclude_fully_refunded and ch["refunded"]:
                continue

            cid = ch["customer_id"]
            currency = ch["currency"]
            raw_amount = max(0, ch["amount"] - ch["amount_refunded"]) if deduct_refunds else ch["amount"]
            actual_amount = format_stripe_amount(raw_amount, currency)

            if cid in range_customers:
                in_general_pay = True
                if only_payments_in_range:
                    if start_ts is not None and ch["created"] < start_ts:
                        in_general_pay = False
                    if end_ts is not None and ch["created"] > end_ts:
                        in_general_pay = False
                if in_general_pay:
                    payment_stats[cid]["count"] += 1
                    payment_stats[cid]["amount_by_currency"][currency] += actual_amount

            if start_ts is not None and ch["created"] < start_ts:
                continue
            if end_ts is not None and ch["created"] > end_ts:
                continue
            if actual_amount <= 0:
                continue

            if cid not in owned_sub_cache:
                owned_sub_cache[cid] = resolve_customer_sub_label(
                    customer_subs.get(cid, []),
                    fallback=ONE_TIME_PAY_LABEL,
                    exclude_incomplete=exclude_incomplete_subs,
                )
            owned_sub = owned_sub_cache[cid]

            inv_id = ch["inv_id"]
            is_sub_payment = False
            shares_list = []

            if inv_id and inv_id in inv_to_info:
                has_sub_line, line_entries = inv_to_info[inv_id]
                if has_sub_line:
                    is_sub_payment = True
                    if not line_entries:
                        line_entries = [(owned_sub if owned_sub != ONE_TIME_PAY_LABEL else "Suscripción sin nombre", 1)]

                    grouped_lines = defaultdict(int)
                    for lbl, l_amt in line_entries:
                        grouped_lines[lbl] += l_amt

                    if len(grouped_lines) == 1:
                        only_lbl = next(iter(grouped_lines.keys()))
                        shares_list = [(only_lbl, actual_amount)]
                    else:
                        pos_weights = {lbl: max(0, amt) for lbl, amt in grouped_lines.items()}
                        total_w = sum(pos_weights.values())
                        if total_w <= 0:
                            each_share = actual_amount / len(grouped_lines)
                            shares_list = [(lbl, each_share) for lbl in grouped_lines]
                        else:
                            shares_list = [
                                (lbl, actual_amount * (w / total_w))
                                for lbl, w in pos_weights.items()
                                if w > 0
                            ]

            if not is_sub_payment:
                source_lbl = "Pago directo (con suscripción)" if owned_sub != ONE_TIME_PAY_LABEL else "Pago único (sin suscripción)"
                shares_list = [(owned_sub, actual_amount)]
            else:
                source_lbl = "Factura de suscripción"

            cust_obj = customers[cid]
            pay_dt = ts_to_dt(ch["created"], tz_obj)

            for lbl, share_amt in shares_list:
                rounded_amt = round(share_amt, 2)
                if rounded_amt <= 0:
                    continue
                all_payment_events.append({
                    "account": account_name,
                    "charge_id": ch["id"],
                    "customer_id": cid,
                    "customer_name": cust_obj["name"],
                    "email": cust_obj["email"],
                    "coordinator": cust_obj["coordinator"],
                    "subscription": lbl,
                    "is_sub_payment": is_sub_payment,
                    "source": source_lbl,
                    "created_ts": ch["created"],
                    "created_str": pay_dt.strftime("%Y-%m-%d %H:%M:%S"),
                    "year": pay_dt.strftime("%Y"),
                    "month": pay_dt.strftime("%m"),
                    "year_month": pay_dt.strftime("%Y-%m"),
                    "currency": currency,
                    "amount": rounded_amt,
                })

        for cid, cust in range_customers.items():
            reg_dt = ts_to_dt(cust["created"], tz_obj)
            subscription_name = resolve_customer_sub_label(
                customer_subs.get(cid, []),
                fallback=INACTIVE_SUB_LABEL,
                exclude_incomplete=exclude_incomplete_subs,
            )

            stats = payment_stats.get(cid)
            pay_count = stats["count"] if stats else 0
            amt_dict = dict(stats["amount_by_currency"]) if stats else {}

            if amt_dict:
                currencies = list(amt_dict.keys())
                primary_cur = currencies[0]
                total_amount = round(sum(amt_dict.values()), 2)
                currency_display = (
                    ", ".join(f"{c} {v:,.2f}" for c, v in amt_dict.items())
                    if len(currencies) > 1
                    else primary_cur
                )
            else:
                total_amount = 0.0
                currency_display = "-"

            all_patients.append({
                "account": account_name,
                "id": cid,
                "name": cust["name"],
                "email": cust["email"],
                "coordinator": cust["coordinator"],
                "subscription": subscription_name,
                "created_ts": cust["created"],
                "created_str": reg_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "year": reg_dt.strftime("%Y"),
                "month": reg_dt.strftime("%m"),
                "year_month": reg_dt.strftime("%Y-%m"),
                "pay_count": pay_count,
                "total_amount": total_amount,
                "amounts_by_currency": {k: round(v, 2) for k, v in amt_dict.items()},
                "currency": currency_display,
            })

    all_patients.sort(key=lambda x: x["created_ts"], reverse=True)
    all_sub_events.sort(key=lambda x: x["created_ts"], reverse=True)
    all_payment_events.sort(key=lambda x: x["created_ts"], reverse=True)
    return all_patients, all_sub_events, all_payment_events, total_skipped


HYBRID_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.3/dist/chart.umd.min.js"></script>
<style>
  :root {
    --bg: #f8fafc;
    --surface: #ffffff;
    --surface-subtle: #f1f5f9;
    --text: #0f172a;
    --text-secondary: #475569;
    --muted: #64748b;
    --border: #e2e8f0;
    --border-subtle: #f1f5f9;
    --primary: #0284c7;
    --primary-hover: #0369a1;
    --primary-soft: #e0f2fe;
    --green: #059669;
    --radius-sm: 6px;
    --radius-md: 10px;
    --shadow-sm: 0 1px 2px rgba(15, 23, 42, 0.04);
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0; background: transparent; color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, sans-serif;
    -webkit-font-smoothing: antialiased;
    line-height: 1.45;
  }
  .hybrid-root { padding: 2px 2px 14px 2px; }
  .nav-bar {
    display: flex; align-items: center; justify-content: space-between;
    gap: 12px; margin-bottom: 16px; flex-wrap: wrap;
  }
  .page-nav {
    display: inline-flex; background: var(--surface-subtle); padding: 4px;
    border-radius: 10px; border: 1px solid var(--border); gap: 4px;
  }
  .page-btn {
    display: inline-flex; align-items: center; gap: 7px; padding: 8px 18px;
    border-radius: 7px; border: none; background: transparent; color: var(--muted);
    font-size: 13.5px; font-weight: 600; cursor: pointer; transition: all 0.15s;
  }
  .page-btn svg { width: 15px; height: 15px; }
  .page-btn:hover { color: var(--text); }
  .page-btn.active {
    background: var(--surface); color: var(--primary);
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.08);
  }
  .meta-right { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
  .meta-summary { font-size: 12px; color: var(--muted); }
  .sync-pill {
    display: inline-flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 500;
    color: var(--text-secondary); background: var(--surface); border: 1px solid var(--border);
    padding: 4px 10px; border-radius: 999px;
  }
  .sync-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--green); display: inline-block; }
  .main-page { display: none; }
  .main-page.active { display: block; }
  .btn {
    display: inline-flex; align-items: center; justify-content: center; gap: 6px;
    height: 30px; padding: 0 11px; border-radius: var(--radius-sm);
    border: 1px solid var(--border); background: var(--surface); color: var(--text-secondary);
    font-size: 12px; font-weight: 600; cursor: pointer; transition: all 0.15s; white-space: nowrap;
  }
  .btn:hover { background: var(--surface-subtle); color: var(--text); border-color: #cbd5e1; }
  .btn svg { width: 14px; height: 14px; flex-shrink: 0; }
  select, input[type="text"] {
    height: 34px; padding: 0 10px; border: 1px solid var(--border); border-radius: var(--radius-sm);
    font-size: 12.5px; font-family: inherit; background: var(--surface); color: var(--text);
    outline: none; transition: border-color 0.15s, box-shadow 0.15s;
  }
  select:focus, input[type="text"]:focus {
    border-color: var(--primary); box-shadow: 0 0 0 3px rgba(2, 132, 199, 0.12);
  }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(205px, 1fr)); gap: 14px; margin-bottom: 16px; }
  .kpi-card {
    background: var(--surface); padding: 16px 20px; border-radius: var(--radius-md);
    border: 1px solid var(--border); box-shadow: var(--shadow-sm);
  }
  .kpi-card .label { font-size: 12px; font-weight: 500; color: var(--muted); margin-bottom: 6px; }
  .kpi-card .val { font-size: 24px; font-weight: 700; letter-spacing: -0.02em; font-variant-numeric: tabular-nums; color: var(--text); }
  .kpi-card .sub { font-size: 12px; font-weight: 500; color: var(--green); margin-top: 4px; }
  .filter-bar {
    display: flex; flex-wrap: wrap; gap: 8px; align-items: center; background: var(--surface);
    padding: 10px 14px; border-radius: var(--radius-md); border: 1px solid var(--border);
    box-shadow: var(--shadow-sm); margin-bottom: 16px;
  }
  .filter-label { font-size: 12px; font-weight: 600; color: var(--muted); display: inline-flex; align-items: center; gap: 5px; margin-right: 4px; }
  .filter-label svg { width: 14px; height: 14px; }
  .filter-check { font-size: 12.5px; color: var(--text-secondary); display: inline-flex; align-items: center; gap: 6px; cursor: pointer; padding: 0 6px; }
  .filter-check input { accent-color: var(--primary); cursor: pointer; }
  .tabs { display: flex; gap: 20px; border-bottom: 1px solid var(--border); margin-bottom: 16px; padding: 0 4px; }
  .tab-btn {
    padding: 10px 2px; border: none; border-bottom: 2px solid transparent; background: transparent;
    font-size: 13.5px; font-weight: 600; color: var(--muted); cursor: pointer; transition: all 0.15s;
  }
  .tab-btn:hover { color: var(--text); }
  .tab-btn.active { color: var(--primary); border-bottom-color: var(--primary); }
  .tab-pane { display: none; }
  .tab-pane.active { display: block; }
  .panel {
    background: var(--surface); border-radius: var(--radius-md); padding: 18px 20px;
    border: 1px solid var(--border); box-shadow: var(--shadow-sm); margin-bottom: 16px;
  }
  .charts-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 16px; }
  @media (max-width: 980px) { .charts-grid { grid-template-columns: 1fr; } }
  .chart-card {
    background: var(--surface); padding: 18px 20px; border-radius: var(--radius-md);
    border: 1px solid var(--border); box-shadow: var(--shadow-sm);
  }
  .chart-card h3 { margin: 0; font-size: 14.5px; font-weight: 600; color: var(--text); }
  .chart-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 14px; gap: 10px; flex-wrap: wrap; }
  .chart-toolbar { display: flex; align-items: center; gap: 8px; font-size: 12.5px; color: var(--muted); }
  .chart-toolbar select { height: 30px; font-size: 12.5px; }
  .chart-wrap { position: relative; height: 320px; }
  .rank-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
  @media (max-width: 1100px) { .rank-grid { grid-template-columns: 1fr; } }
  .table-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; flex-wrap: wrap; gap: 10px; }
  .table-header h3 { margin: 0; font-size: 14.5px; font-weight: 600; color: var(--text); }
  .table-actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .total-pill {
    font-size: 12.5px; font-weight: 600; color: var(--primary-hover); background: var(--primary-soft);
    padding: 5px 12px; border-radius: 999px; font-variant-numeric: tabular-nums;
  }
  .table-scroll { overflow-x: auto; max-height: 480px; border: 1px solid var(--border-subtle); border-radius: var(--radius-sm); }
  .table-scroll::-webkit-scrollbar { width: 7px; height: 7px; }
  .table-scroll::-webkit-scrollbar-track { background: #f8fafc; }
  .table-scroll::-webkit-scrollbar-thumb { background: #cbd5e1; border-radius: 999px; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { padding: 10px 14px; border-bottom: 1px solid var(--border-subtle); text-align: left; }
  th {
    background: #f8fafc; color: var(--muted); font-size: 11.5px; font-weight: 600;
    text-transform: uppercase; letter-spacing: 0.03em; position: sticky; top: 0; z-index: 1;
    cursor: pointer; user-select: none; white-space: nowrap; border-bottom: 1px solid var(--border);
  }
  th:hover { background: #f1f5f9; color: var(--text); }
  th::after { content: " ↕"; opacity: 0.35; font-size: 10px; }
  tr:last-child td { border-bottom: none; }
  tr:hover td { background: #f8fafc; }
  .num { text-align: right; font-variant-numeric: tabular-nums; }
  code {
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    background: var(--surface-subtle); color: var(--text-secondary); padding: 2px 6px; border-radius: 4px; font-size: 11.5px;
  }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; background: #f1f5f9; color: #334155; font-weight: 600; }
  .badge-sub { display: inline-block; padding: 3px 9px; border-radius: 6px; font-size: 12px; font-weight: 600; white-space: nowrap; }
  .badge-acc { display: inline-block; padding: 2px 7px; border-radius: 5px; font-size: 11px; font-weight: 700; letter-spacing: 0.02em; }
  .badge-sdb { background: #e0f2fe; color: #0369a1; }
  .badge-pdb { background: #fef3c7; color: #92400e; }
</style>
</head>
<body>
<div class="hybrid-root" id="hybridRoot">

  <div class="nav-bar">
    <div class="page-nav">
      <button class="page-btn active" onclick="switchMainPage('pageGeneral', this)">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/></svg>
        General
      </button>
      <button class="page-btn" onclick="switchMainPage('pageSuscriptores', this)">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>
        Suscriptores
      </button>
      <button class="page-btn" onclick="switchMainPage('pagePagos', this)">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="1" y="4" width="22" height="16" rx="2" ry="2"/><line x1="1" y1="10" x2="23" y2="10"/></svg>
        Pagos
      </button>
    </div>

    <div class="meta-right">
      <span id="metaInfo" class="meta-summary"></span>
      <span class="sync-pill">
        <span class="sync-dot"></span>
        <span id="syncInfo"></span>
      </span>
    </div>
  </div>

  <!-- ================= PÁGINA 1: GENERAL ================= -->
  <div id="pageGeneral" class="main-page active">
    <div class="kpis" id="kpiArea"></div>

    <div class="filter-bar">
      <span class="filter-label">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/></svg>
        Filtros
      </span>
      <select id="filterAccount" onchange="applyInteractiveFilters()"><option value="">Todas las clínicas (SDB + PDB)</option></select>
      <select id="filterYear" onchange="applyInteractiveFilters()"><option value="">Todos los años</option></select>
      <select id="filterCoord" onchange="applyInteractiveFilters()"><option value="">Todos los coordinadores</option></select>
      <select id="filterSub" onchange="applyInteractiveFilters()"><option value="">Todas las suscripciones</option></select>
      <input type="text" id="filterSearch" placeholder="Buscar nombre, email o ID..." oninput="applyInteractiveFilters()" style="width:210px;">
      <label class="filter-check">
        <input type="checkbox" id="filterPaidOnly" onchange="applyInteractiveFilters()"> Solo con pagos
      </label>
      <button class="btn" onclick="resetFilters()" style="margin-left:auto;">Restablecer</button>
    </div>

    <div class="tabs">
      <button class="tab-btn active" onclick="switchTab('tabMainSummary', this)">Resumen mensual</button>
      <button class="tab-btn" onclick="switchTab('tabRankings', this)">Rankings</button>
      <button class="tab-btn" onclick="switchTab('tabPatients', this)">Detalle de pacientes</button>
    </div>

    <div id="tabMainSummary" class="tab-pane active">
      <div class="charts-grid">
        <div class="chart-card">
          <div class="chart-head">
            <h3 id="chartTitleUsers">Nuevos pacientes por mes</h3>
            <div class="chart-toolbar">
              <span>Agrupar:</span>
              <select id="chartGroupBy" onchange="renderMonthlyChartsOnly()">
                <option value="subscription">Suscripción</option>
                <option value="coordinator">Coordinador</option>
              </select>
            </div>
          </div>
          <div class="chart-wrap"><canvas id="chartNewUsers"></canvas></div>
        </div>
        <div class="chart-card">
          <div class="chart-head">
            <h3 id="chartTitleRev">Importe pagado por mes</h3>
          </div>
          <div class="chart-wrap"><canvas id="chartRevenue"></canvas></div>
        </div>
      </div>

      <div class="panel">
        <div class="table-header">
          <h3>Desglose mensual (Año-Mes × Coordinador × Suscripción)</h3>
          <button class="btn" onclick="exportMainSummaryCsv()">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
            Exportar CSV
          </button>
        </div>
        <div class="table-scroll">
          <table id="summaryTable">
            <thead>
              <tr>
                <th onclick="sortHtmlTable('summaryTable', 0, false)">Año</th>
                <th onclick="sortHtmlTable('summaryTable', 1, false)">Mes</th>
                <th onclick="sortHtmlTable('summaryTable', 2, false)">Año-Mes</th>
                <th onclick="sortHtmlTable('summaryTable', 3, false)">Coordinador</th>
                <th onclick="sortHtmlTable('summaryTable', 4, false)">Suscripción</th>
                <th class="num" onclick="sortHtmlTable('summaryTable', 5, true)">Nuevos</th>
                <th class="num" onclick="sortHtmlTable('summaryTable', 6, true)">Con pago</th>
                <th class="num" onclick="sortHtmlTable('summaryTable', 7, true)">Conv.</th>
                <th class="num" onclick="sortHtmlTable('summaryTable', 8, true)">Pagos</th>
                <th class="num" onclick="sortHtmlTable('summaryTable', 9, true)">Importe total</th>
                <th onclick="sortHtmlTable('summaryTable', 10, false)">Moneda</th>
              </tr>
            </thead>
            <tbody></tbody>
          </table>
        </div>
      </div>
    </div>

    <div id="tabRankings" class="tab-pane">
      <div class="rank-grid">
        <div class="panel">
          <div class="table-header">
            <h3>Rendimiento por Coordinador</h3>
            <button class="btn" onclick="exportRankCoordCsv()">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
              Exportar CSV
            </button>
          </div>
          <div class="table-scroll">
            <table id="rankCoordTable">
              <thead>
                <tr>
                  <th onclick="sortHtmlTable('rankCoordTable', 0, false)">Coordinador</th>
                  <th class="num" onclick="sortHtmlTable('rankCoordTable', 1, true)">Nuevos</th>
                  <th class="num" onclick="sortHtmlTable('rankCoordTable', 2, true)">Con pago</th>
                  <th class="num" onclick="sortHtmlTable('rankCoordTable', 3, true)">Conv.</th>
                  <th class="num" onclick="sortHtmlTable('rankCoordTable', 4, true)">Pagos</th>
                  <th class="num" onclick="sortHtmlTable('rankCoordTable', 5, true)">Importe</th>
                  <th onclick="sortHtmlTable('rankCoordTable', 6, false)">Moneda</th>
                </tr>
              </thead>
              <tbody></tbody>
            </table>
          </div>
        </div>

        <div class="panel">
          <div class="table-header">
            <h3>Rendimiento por Suscripción</h3>
            <button class="btn" onclick="exportRankSubCsv()">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
              Exportar CSV
            </button>
          </div>
          <div class="table-scroll">
            <table id="rankSubTable">
              <thead>
                <tr>
                  <th onclick="sortHtmlTable('rankSubTable', 0, false)">Suscripción</th>
                  <th class="num" onclick="sortHtmlTable('rankSubTable', 1, true)">Nuevos</th>
                  <th class="num" onclick="sortHtmlTable('rankSubTable', 2, true)">Con pago</th>
                  <th class="num" onclick="sortHtmlTable('rankSubTable', 3, true)">Conv.</th>
                  <th class="num" onclick="sortHtmlTable('rankSubTable', 4, true)">Pagos</th>
                  <th class="num" onclick="sortHtmlTable('rankSubTable', 5, true)">Importe</th>
                  <th onclick="sortHtmlTable('rankSubTable', 6, false)">Moneda</th>
                </tr>
              </thead>
              <tbody></tbody>
            </table>
          </div>
        </div>
      </div>
    </div>

    <div id="tabPatients" class="tab-pane">
      <div class="panel">
        <div class="table-header">
          <h3 id="patientTableTitle">Lista detallada de pacientes</h3>
          <button class="btn" onclick="exportPatientsCsv()">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
            Exportar CSV
          </button>
        </div>
        <div class="table-scroll">
          <table id="patientTable">
            <thead>
              <tr>
                <th onclick="sortHtmlTable('patientTable', 0, false)">Cuenta</th>
                <th onclick="sortHtmlTable('patientTable', 1, false)">ID Paciente</th>
                <th onclick="sortHtmlTable('patientTable', 2, false)">Nombre</th>
                <th onclick="sortHtmlTable('patientTable', 3, false)">Coordinador</th>
                <th onclick="sortHtmlTable('patientTable', 4, false)">Suscripción</th>
                <th onclick="sortHtmlTable('patientTable', 5, false)">Email</th>
                <th onclick="sortHtmlTable('patientTable', 6, false)">Registro</th>
                <th class="num" onclick="sortHtmlTable('patientTable', 7, true)">Pagos</th>
                <th class="num" onclick="sortHtmlTable('patientTable', 8, true)">Importe</th>
                <th onclick="sortHtmlTable('patientTable', 9, false)">Moneda</th>
              </tr>
            </thead>
            <tbody></tbody>
          </table>
        </div>
      </div>
    </div>
  </div>

  <!-- ================= PÁGINA 2: SUSCRIPTORES ================= -->
  <div id="pageSuscriptores" class="main-page">
    <div class="kpis" id="subKpiArea"></div>

    <div class="filter-bar">
      <span class="filter-label">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/></svg>
        Filtros
      </span>
      <select id="subFilterAccount" onchange="applySubFilters()"><option value="">Todas las clínicas (SDB + PDB)</option></select>
      <select id="subFilterYear" onchange="applySubFilters()"><option value="">Todos los años</option></select>
      <select id="subFilterCoord" onchange="applySubFilters()"><option value="">Todos los coordinadores</option></select>
      <select id="subFilterSub" onchange="applySubFilters()"><option value="">Todas las suscripciones</option></select>
      <input type="text" id="subFilterSearch" placeholder="Buscar nombre, email o ID..." oninput="applySubFilters()" style="width:200px;">
      <label class="filter-check">
        <input type="checkbox" id="subBreakByPlan" checked onchange="applySubFilters()"> Desglosar por plan
      </label>
      <button class="btn" onclick="resetSubFilters()" style="margin-left:auto;">Restablecer</button>
    </div>

    <div class="chart-card" style="margin-bottom:16px;">
      <div class="chart-head">
        <h3 id="subChartTitle">Evolución mensual de suscriptores</h3>
        <div class="chart-toolbar">
          <span>Métrica:</span>
          <select id="subChartMetric" onchange="renderSubChart()">
            <option value="unique">Suscriptores únicos</option>
            <option value="subs">Suscripciones creadas</option>
          </select>
        </div>
      </div>
      <div class="chart-wrap"><canvas id="chartSubLine"></canvas></div>
    </div>

    <div class="panel">
      <div class="table-header">
        <h3>Resumen de nuevos suscriptores</h3>
        <div class="table-actions">
          <span id="subTotalBadge" class="total-pill">Únicos: 0 · Suscripciones: 0</span>
          <button class="btn" onclick="exportSuscriptoresCsv()">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
            Exportar CSV
          </button>
        </div>
      </div>
      <div class="table-scroll">
        <table id="SuscriptoresTable">
          <thead></thead>
          <tbody></tbody>
        </table>
      </div>
    </div>

    <div class="panel">
      <div class="table-header">
        <h3 id="subDetailTitle">Detalle de suscriptores</h3>
        <button class="btn" onclick="exportSuscriptoresDetailCsv()">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
          Exportar CSV
        </button>
      </div>
      <div class="table-scroll">
        <table id="SuscriptoresDetailTable">
          <thead>
            <tr>
              <th onclick="sortHtmlTable('SuscriptoresDetailTable', 0, false)">Cuenta</th>
              <th onclick="sortHtmlTable('SuscriptoresDetailTable', 1, false)">ID Paciente</th>
              <th onclick="sortHtmlTable('SuscriptoresDetailTable', 2, false)">Nombre</th>
              <th onclick="sortHtmlTable('SuscriptoresDetailTable', 3, false)">Coordinador</th>
              <th onclick="sortHtmlTable('SuscriptoresDetailTable', 4, false)">Contenido de suscripción</th>
              <th onclick="sortHtmlTable('SuscriptoresDetailTable', 5, false)">Estado</th>
              <th onclick="sortHtmlTable('SuscriptoresDetailTable', 6, false)">Registro cliente</th>
              <th onclick="sortHtmlTable('SuscriptoresDetailTable', 7, false)">Fecha suscripción</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </div>
  </div>

  <!-- ================= PÁGINA 3: PAGOS ================= -->
  <div id="pagePagos" class="main-page">
    <div class="kpis" id="payKpiArea"></div>

    <div class="filter-bar">
      <span class="filter-label">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/></svg>
        Filtros
      </span>
      <select id="payFilterAccount" onchange="applyPayFilters()"><option value="">Todas las clínicas (SDB + PDB)</option></select>
      <select id="payFilterYear" onchange="applyPayFilters()"><option value="">Todos los años</option></select>
      <select id="payFilterCoord" onchange="applyPayFilters()"><option value="">Todos los coordinadores</option></select>
      <select id="payFilterSub" onchange="applyPayFilters()"><option value="">Todas las suscripciones</option></select>
      <select id="payFilterMode" onchange="applyPayFilters()">
        <option value="all">Todos los pagos</option>
        <option value="sub_only">Solo facturas de suscripción</option>
      </select>
      <input type="text" id="payFilterSearch" placeholder="Buscar nombre, email o ID..." oninput="applyPayFilters()" style="width:190px;">
      <button class="btn" onclick="resetPayFilters()" style="margin-left:auto;">Restablecer</button>
    </div>

    <div class="chart-card" style="margin-bottom:16px;">
      <div class="chart-head">
        <h3 id="payChartTitle">Evolución mensual de pagos</h3>
        <div class="chart-toolbar">
          <span>Métrica:</span>
          <select id="payChartMetric" onchange="renderPayChart()">
            <option value="amount">Importe total pagado</option>
            <option value="payers">Pagadores únicos</option>
            <option value="count">N.º de pagos</option>
          </select>
        </div>
      </div>
      <div class="chart-wrap"><canvas id="chartPayLine"></canvas></div>
    </div>

    <div class="panel">
      <div class="table-header">
        <h3>Resumen de pagos</h3>
        <div class="table-actions">
          <span id="payTotalBadge" class="total-pill">Total depositado: 0,00</span>
          <button class="btn" onclick="exportPagosCsv()">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
            Exportar CSV
          </button>
        </div>
      </div>
      <div class="table-scroll">
        <table id="pagosTable">
          <thead>
            <tr>
              <th onclick="sortHtmlTable('pagosTable', 0, false)">Año</th>
              <th onclick="sortHtmlTable('pagosTable', 1, false)">Mes</th>
              <th onclick="sortHtmlTable('pagosTable', 2, false)">Año-Mes</th>
              <th onclick="sortHtmlTable('pagosTable', 3, false)">Coordinador</th>
              <th onclick="sortHtmlTable('pagosTable', 4, false)">Suscripción</th>
              <th class="num" onclick="sortHtmlTable('pagosTable', 5, true)">Pagadores</th>
              <th class="num" onclick="sortHtmlTable('pagosTable', 6, true)">Pagos</th>
              <th class="num" onclick="sortHtmlTable('pagosTable', 7, true)">Importe total</th>
              <th onclick="sortHtmlTable('pagosTable', 8, false)">Moneda</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </div>

    <div class="panel">
      <div class="table-header">
        <h3 id="payDetailTitle">Detalle de pagos</h3>
        <button class="btn" onclick="exportPagosDetailCsv()">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
          Exportar CSV
        </button>
      </div>
      <div class="table-scroll">
        <table id="pagosDetailTable">
          <thead>
            <tr>
              <th onclick="sortHtmlTable('pagosDetailTable', 0, false)">Cuenta</th>
              <th onclick="sortHtmlTable('pagosDetailTable', 1, false)">ID Pago</th>
              <th onclick="sortHtmlTable('pagosDetailTable', 2, false)">Paciente</th>
              <th onclick="sortHtmlTable('pagosDetailTable', 3, false)">Coordinador</th>
              <th onclick="sortHtmlTable('pagosDetailTable', 4, false)">Suscripción</th>
              <th onclick="sortHtmlTable('pagosDetailTable', 5, false)">Origen</th>
              <th onclick="sortHtmlTable('pagosDetailTable', 6, false)">Fecha pago</th>
              <th class="num" onclick="sortHtmlTable('pagosDetailTable', 7, true)">Importe</th>
              <th onclick="sortHtmlTable('pagosDetailTable', 8, false)">Moneda</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </div>
  </div>

</div>

<script>
const BOOT_DATA = __HYBRID_DATA_JSON__;

const INACTIVE_SUB_LABEL = "Suscripción No Activo";
const ONE_TIME_PAY_LABEL = "Sin suscripción (Pago único)";

if (typeof Chart !== "undefined") {
  Chart.defaults.font.family = '-apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, sans-serif';
  Chart.defaults.color = "#64748b";
  Chart.defaults.plugins.tooltip.backgroundColor = "#0f172a";
  Chart.defaults.plugins.tooltip.padding = 10;
  Chart.defaults.plugins.tooltip.cornerRadius = 8;
}

let rawPatients = BOOT_DATA.patients || [];
let rawSubEvents = BOOT_DATA.sub_events || [];
let rawPaymentEvents = BOOT_DATA.payment_events || [];

let currentFiltered = [];
let currentSummaryRows = [];
let currentRankCoordRows = [];
let currentRankSubRows = [];

let currentSubFiltered = [];
let currentSuscriptoresRows = [];

let currentPayFiltered = [];
let currentPagosRows = [];

let subColorMap = {};
let chartUsersInst = null;
let chartRevInst = null;
let chartSubInst = null;
let chartPayInst = null;

const SUB_BADGE_THEMES = [
  { bg: "#eff6ff", fg: "#1d4ed8", chart: "#2563eb" },
  { bg: "#ecfdf5", fg: "#047857", chart: "#059669" },
  { bg: "#fffbeb", fg: "#b45309", chart: "#d97706" },
  { bg: "#f5f3ff", fg: "#6d28d9", chart: "#7c3aed" },
  { bg: "#fdf2f8", fg: "#be185d", chart: "#db2777" },
  { bg: "#ecfeff", fg: "#0e7490", chart: "#0891b2" },
  { bg: "#fff7ed", fg: "#c2410c", chart: "#ea580c" },
  { bg: "#eef2ff", fg: "#4338ca", chart: "#4f46e5" },
  { bg: "#f7fee7", fg: "#4d7c0f", chart: "#65a30d" },
  { bg: "#fdf4ff", fg: "#a21caf", chart: "#c026d3" },
  { bg: "#f0fdfa", fg: "#0f766e", chart: "#0d9488" },
  { bg: "#fff1f2", fg: "#be123c", chart: "#e11d48" },
];
const INACTIVE_SUB_THEME = { bg: "#f1f5f9", fg: "#475569", chart: "#94a3b8" };
const PALETTE = SUB_BADGE_THEMES.map(t => t.chart);

function resizeFrame() {
  try {
    const root = document.getElementById("hybridRoot");
    if (window.frameElement && root) {
      window.frameElement.style.height = (root.offsetHeight + 24) + "px";
    }
  } catch (_) {}
}

function buildSubColorMap() {
  subColorMap = {};
  subColorMap[INACTIVE_SUB_LABEL] = INACTIVE_SUB_THEME;
  subColorMap[ONE_TIME_PAY_LABEL] = INACTIVE_SUB_THEME;

  const subSet = new Set();
  rawPatients.forEach(p => { if (p.subscription && p.subscription !== INACTIVE_SUB_LABEL) subSet.add(p.subscription); });
  rawSubEvents.forEach(s => { if (s.subscription && s.subscription !== INACTIVE_SUB_LABEL) subSet.add(s.subscription); });
  rawPaymentEvents.forEach(p => {
    if (p.subscription && p.subscription !== INACTIVE_SUB_LABEL && p.subscription !== ONE_TIME_PAY_LABEL) {
      subSet.add(p.subscription);
    }
  });

  const uniqueSubs = Array.from(subSet).sort((a, b) => a.localeCompare(b, "es"));
  uniqueSubs.forEach((sub, idx) => {
    subColorMap[sub] = SUB_BADGE_THEMES[idx % SUB_BADGE_THEMES.length];
  });
}

function renderSubBadge(subName) {
  const theme = subColorMap[subName] || (
    (subName === INACTIVE_SUB_LABEL || subName === ONE_TIME_PAY_LABEL) ? INACTIVE_SUB_THEME : SUB_BADGE_THEMES[0]
  );
  return `<span class="badge-sub" style="background:${theme.bg}; color:${theme.fg};">${escapeHtml(subName)}</span>`;
}

function renderAccountBadge(accName) {
  const cls = accName === "SDB" ? "badge-sdb" : (accName === "PDB" ? "badge-pdb" : "");
  return `<span class="badge-acc ${cls}">${escapeHtml(accName)}</span>`;
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function fmtNum(n, decimals = 2) {
  return Number(n || 0).toLocaleString("es-ES", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

function switchMainPage(pageId, btnEl) {
  document.querySelectorAll(".main-page").forEach(el => el.classList.remove("active"));
  document.querySelectorAll(".page-btn").forEach(el => el.classList.remove("active"));
  document.getElementById(pageId).classList.add("active");
  btnEl.classList.add("active");
  setTimeout(() => {
    if (pageId === "pageSuscriptores") renderSubChart();
    if (pageId === "pagePagos") renderPayChart();
    resizeFrame();
  }, 30);
}

function fillSelect(id, defaultLabel, items, labelFn = x => x) {
  const sel = document.getElementById(id);
  const prev = sel.value;
  sel.innerHTML = `<option value="">${defaultLabel}</option>`;
  items.forEach(v => {
    sel.innerHTML += `<option value="${escapeHtml(v)}">${escapeHtml(labelFn(v))}</option>`;
  });
  if (items.includes(prev)) sel.value = prev;
}

/* ==================== PÁGINA 1: GENERAL ==================== */
function populateFilterOptions() {
  const accSet = new Set(), yearSet = new Set(), coordSet = new Set(), subSet = new Set();
  rawPatients.forEach(p => {
    accSet.add(p.account); yearSet.add(p.year); coordSet.add(p.coordinator); subSet.add(p.subscription);
  });
  fillSelect("filterAccount", "Todas las clínicas (SDB + PDB)", Array.from(accSet).sort((a, b) => a.localeCompare(b, "es")));
  fillSelect("filterYear", "Todos los años", Array.from(yearSet).sort().reverse(), y => `Año ${y}`);
  fillSelect("filterCoord", "Todos los coordinadores", Array.from(coordSet).sort((a, b) => a.localeCompare(b, "es")));
  fillSelect("filterSub", "Todas las suscripciones", Array.from(subSet).sort((a, b) => a.localeCompare(b, "es")));
}

function resetFilters() {
  document.getElementById("filterAccount").value = "";
  document.getElementById("filterYear").value = "";
  document.getElementById("filterCoord").value = "";
  document.getElementById("filterSub").value = "";
  document.getElementById("filterSearch").value = "";
  document.getElementById("filterPaidOnly").checked = false;
  applyInteractiveFilters();
}

function applyInteractiveFilters() {
  const aVal = document.getElementById("filterAccount").value;
  const yVal = document.getElementById("filterYear").value;
  const cVal = document.getElementById("filterCoord").value;
  const sVal = document.getElementById("filterSub").value;
  const q = document.getElementById("filterSearch").value.trim().toLowerCase();
  const paidOnly = document.getElementById("filterPaidOnly").checked;

  currentFiltered = rawPatients.filter(p => {
    if (aVal && p.account !== aVal) return false;
    if (yVal && p.year !== yVal) return false;
    if (cVal && p.coordinator !== cVal) return false;
    if (sVal && p.subscription !== sVal) return false;
    if (paidOnly && p.pay_count <= 0) return false;
    if (q) {
      const hay = `${p.account} ${p.id} ${p.name} ${p.coordinator} ${p.subscription} ${p.email}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  renderKPIs();
  renderMainSummaryTable();
  renderMonthlyChartsOnly();
  renderRankings();
  renderPatientTable();
  setTimeout(resizeFrame, 30);
}

function renderKPIs() {
  const total = currentFiltered.length;
  const paidCount = currentFiltered.filter(p => p.pay_count > 0).length;
  const conv = total ? (paidCount / total * 100).toFixed(1) : "0.0";
  const payTimes = currentFiltered.reduce((s, p) => s + p.pay_count, 0);
  const rev = currentFiltered.reduce((s, p) => s + p.total_amount, 0);
  const coordCount = new Set(currentFiltered.map(p => p.coordinator)).size;
  const subCount = new Set(currentFiltered.filter(p => p.subscription !== INACTIVE_SUB_LABEL).map(p => p.subscription)).size;

  const curs = new Set();
  currentFiltered.forEach(p => Object.keys(p.amounts_by_currency || {}).forEach(c => curs.add(c)));
  const curLabel = curs.size === 1 ? Array.from(curs)[0] : (curs.size > 1 ? "Varias monedas" : "-");

  document.getElementById("kpiArea").innerHTML = `
    <div class="kpi-card"><div class="label">Total pacientes</div><div class="val">${total.toLocaleString("es-ES")}</div></div>
    <div class="kpi-card"><div class="label">Pacientes con pagos</div><div class="val">${paidCount.toLocaleString("es-ES")}</div><div class="sub">Conversión ${conv}%</div></div>
    <div class="kpi-card"><div class="label">Transacciones</div><div class="val">${payTimes.toLocaleString("es-ES")}</div></div>
    <div class="kpi-card"><div class="label">Importe pagado (${escapeHtml(curLabel)})</div><div class="val">${fmtNum(rev)}</div></div>
    <div class="kpi-card"><div class="label">Coordinadores / Planes</div><div class="val">${coordCount} / ${subCount}</div></div>
  `;
}

function renderMainSummaryTable() {
  const map = new Map();
  currentFiltered.forEach(p => {
    const key = `${p.year_month}|||${p.coordinator}|||${p.subscription}`;
    if (!map.has(key)) {
      map.set(key, {
        year: p.year, month: p.month, year_month: p.year_month,
        coordinator: p.coordinator, subscription: p.subscription,
        new_users: 0, paid_users: 0, pay_count: 0, total_amount: 0, currencies: {},
      });
    }
    const item = map.get(key);
    item.new_users += 1;
    if (p.pay_count > 0) item.paid_users += 1;
    item.pay_count += p.pay_count;
    item.total_amount += p.total_amount;
    Object.entries(p.amounts_by_currency || {}).forEach(([c, v]) => {
      item.currencies[c] = (item.currencies[c] || 0) + v;
    });
  });

  currentSummaryRows = Array.from(map.values()).sort((a, b) => {
    if (a.year_month !== b.year_month) return b.year_month.localeCompare(a.year_month);
    if (b.total_amount !== a.total_amount) return b.total_amount - a.total_amount;
    return b.new_users - a.new_users;
  });

  const tbody = document.querySelector("#summaryTable tbody");
  tbody.innerHTML = currentSummaryRows.length ? currentSummaryRows.map(r => {
    const conv = r.new_users ? (r.paid_users / r.new_users * 100) : 0;
    const curKeys = Object.keys(r.currencies);
    const curStr = curKeys.length === 0 ? "-" : (curKeys.length === 1 ? curKeys[0] : curKeys.map(k => `${k} ${fmtNum(r.currencies[k])}`).join(", "));
    return `
      <tr>
        <td>${escapeHtml(r.year)}</td>
        <td>${escapeHtml(r.month)}</td>
        <td><b>${escapeHtml(r.year_month)}</b></td>
        <td><span class="badge">${escapeHtml(r.coordinator)}</span></td>
        <td>${renderSubBadge(r.subscription)}</td>
        <td class="num" data-num="${r.new_users}">${r.new_users}</td>
        <td class="num" data-num="${r.paid_users}">${r.paid_users}</td>
        <td class="num" data-num="${conv.toFixed(1)}">${conv.toFixed(1)}%</td>
        <td class="num" data-num="${r.pay_count}">${r.pay_count}</td>
        <td class="num" data-num="${r.total_amount.toFixed(2)}"><b>${fmtNum(r.total_amount)}</b></td>
        <td>${escapeHtml(curStr)}</td>
      </tr>
    `;
  }).join("") : `<tr><td colspan="11" style="text-align:center; color:var(--muted); padding:32px;">Sin datos para los filtros seleccionados.</td></tr>`;
}

function renderMonthlyChartsOnly() {
  if (typeof Chart === "undefined") return;
  const groupField = document.getElementById("chartGroupBy").value;
  const labelText = groupField === "subscription" ? "suscripción" : "coordinador";
  document.getElementById("chartTitleUsers").innerText = `Nuevos pacientes por mes y ${labelText}`;
  document.getElementById("chartTitleRev").innerText = `Importe pagado por mes y ${labelText}`;

  const ymSet = new Set(), groupSet = new Set(), agg = new Map();
  currentFiltered.forEach(p => {
    const gVal = p[groupField];
    ymSet.add(p.year_month);
    groupSet.add(gVal);
    const key = `${p.year_month}|||${gVal}`;
    if (!agg.has(key)) agg.set(key, { users: 0, rev: 0 });
    const item = agg.get(key);
    item.users += 1;
    item.rev += p.total_amount;
  });

  const months = Array.from(ymSet).sort();
  const groups = Array.from(groupSet).sort((a, b) => a.localeCompare(b, "es"));
  const getChartColor = (g, idx) => (groupField === "subscription" && subColorMap[g]) ? subColorMap[g].chart : PALETTE[idx % PALETTE.length];

  const userDatasets = groups.map((g, idx) => ({
    label: g, data: months.map(ym => agg.get(`${ym}|||${g}`)?.users || 0),
    backgroundColor: getChartColor(g, idx), borderRadius: 4, borderSkipped: false,
  }));
  const revDatasets = groups.map((g, idx) => ({
    label: g, data: months.map(ym => Number((agg.get(`${ym}|||${g}`)?.rev || 0).toFixed(2))),
    backgroundColor: getChartColor(g, idx), borderRadius: 4, borderSkipped: false,
  }));

  if (chartUsersInst) chartUsersInst.destroy();
  if (chartRevInst) chartRevInst.destroy();

  const commonOpts = {
    responsive: true,
    maintainAspectRatio: false,
    interaction: { mode: "index", intersect: false },
    scales: {
      x: { stacked: true, grid: { display: false } },
      y: { stacked: true, beginAtZero: true, border: { display: false }, grid: { color: "#f1f5f9" } },
    },
    plugins: {
      legend: { position: "bottom", labels: { boxWidth: 10, usePointStyle: true, pointStyle: "circle", padding: 14, font: { size: 11.5 } } },
    },
  };
  chartUsersInst = new Chart(document.getElementById("chartNewUsers"), { type: "bar", data: { labels: months, datasets: userDatasets }, options: commonOpts });
  chartRevInst = new Chart(document.getElementById("chartRevenue"), { type: "bar", data: { labels: months, datasets: revDatasets }, options: commonOpts });
}

function buildGroupRank(fieldName) {
  const map = new Map();
  currentFiltered.forEach(p => {
    const key = p[fieldName];
    if (!map.has(key)) map.set(key, { name: key, new_users: 0, paid_users: 0, pay_count: 0, total_amount: 0, currencies: {} });
    const item = map.get(key);
    item.new_users += 1;
    if (p.pay_count > 0) item.paid_users += 1;
    item.pay_count += p.pay_count;
    item.total_amount += p.total_amount;
    Object.entries(p.amounts_by_currency || {}).forEach(([c, v]) => { item.currencies[c] = (item.currencies[c] || 0) + v; });
  });
  return Array.from(map.values()).sort((a, b) => b.total_amount - a.total_amount);
}

function renderRankings() {
  currentRankCoordRows = buildGroupRank("coordinator");
  currentRankSubRows = buildGroupRank("subscription");
  renderRankTable("rankCoordTable", currentRankCoordRows, false);
  renderRankTable("rankSubTable", currentRankSubRows, true);
}

function renderRankTable(tableId, rows, isSubTable) {
  const tbody = document.querySelector(`#${tableId} tbody`);
  tbody.innerHTML = rows.length ? rows.map(r => {
    const conv = r.new_users ? (r.paid_users / r.new_users * 100) : 0;
    const curKeys = Object.keys(r.currencies);
    const curStr = curKeys.length === 0 ? "-" : (curKeys.length === 1 ? curKeys[0] : curKeys.map(k => `${k} ${fmtNum(r.currencies[k])}`).join(", "));
    const nameCell = isSubTable ? renderSubBadge(r.name) : `<span class="badge">${escapeHtml(r.name)}</span>`;
    return `
      <tr>
        <td>${nameCell}</td>
        <td class="num" data-num="${r.new_users}">${r.new_users}</td>
        <td class="num" data-num="${r.paid_users}">${r.paid_users}</td>
        <td class="num" data-num="${conv.toFixed(1)}">${conv.toFixed(1)}%</td>
        <td class="num" data-num="${r.pay_count}">${r.pay_count}</td>
        <td class="num" data-num="${r.total_amount.toFixed(2)}"><b>${fmtNum(r.total_amount)}</b></td>
        <td>${escapeHtml(curStr)}</td>
      </tr>
    `;
  }).join("") : `<tr><td colspan="7" style="text-align:center; color:var(--muted); padding:32px;">Sin datos.</td></tr>`;
}

function renderPatientTable() {
  document.getElementById("patientTableTitle").innerText = `Lista detallada de pacientes (${currentFiltered.length})`;
  const tbody = document.querySelector("#patientTable tbody");
  tbody.innerHTML = currentFiltered.length ? currentFiltered.map(p => `
    <tr>
      <td>${renderAccountBadge(p.account)}</td>
      <td><code>${escapeHtml(p.id)}</code></td>
      <td><b>${escapeHtml(p.name)}</b></td>
      <td><span class="badge">${escapeHtml(p.coordinator)}</span></td>
      <td>${renderSubBadge(p.subscription)}</td>
      <td>${escapeHtml(p.email)}</td>
      <td>${escapeHtml(p.created_str)}</td>
      <td class="num" data-num="${p.pay_count}">${p.pay_count}</td>
      <td class="num" data-num="${p.total_amount.toFixed(2)}"><b>${fmtNum(p.total_amount)}</b></td>
      <td>${escapeHtml(p.currency)}</td>
    </tr>
  `).join("") : `<tr><td colspan="10" style="text-align:center; color:var(--muted); padding:32px;">Sin pacientes.</td></tr>`;
}

function switchTab(tabId, btnEl) {
  document.querySelectorAll("#pageGeneral .tab-pane").forEach(el => el.classList.remove("active"));
  document.querySelectorAll("#pageGeneral .tab-btn").forEach(el => el.classList.remove("active"));
  document.getElementById(tabId).classList.add("active");
  btnEl.classList.add("active");
  setTimeout(resizeFrame, 30);
}

/* ==================== PÁGINA 2: SUSCRIPTORES ==================== */
function populateSubFilterOptions() {
  const accSet = new Set(), yearSet = new Set(), coordSet = new Set(), subSet = new Set();
  rawSubEvents.forEach(s => {
    accSet.add(s.account); yearSet.add(s.year); coordSet.add(s.coordinator); subSet.add(s.subscription);
  });
  fillSelect("subFilterAccount", "Todas las clínicas (SDB + PDB)", Array.from(accSet).sort((a, b) => a.localeCompare(b, "es")));
  fillSelect("subFilterYear", "Todos los años", Array.from(yearSet).sort().reverse(), y => `Año ${y}`);
  fillSelect("subFilterCoord", "Todos los coordinadores", Array.from(coordSet).sort((a, b) => a.localeCompare(b, "es")));
  fillSelect("subFilterSub", "Todas las suscripciones", Array.from(subSet).sort((a, b) => a.localeCompare(b, "es")));
}

function resetSubFilters() {
  document.getElementById("subFilterAccount").value = "";
  document.getElementById("subFilterYear").value = "";
  document.getElementById("subFilterCoord").value = "";
  document.getElementById("subFilterSub").value = "";
  document.getElementById("subFilterSearch").value = "";
  applySubFilters();
}

function applySubFilters() {
  const aVal = document.getElementById("subFilterAccount").value;
  const yVal = document.getElementById("subFilterYear").value;
  const cVal = document.getElementById("subFilterCoord").value;
  const sVal = document.getElementById("subFilterSub").value;
  const q = document.getElementById("subFilterSearch").value.trim().toLowerCase();
  const breakByPlan = document.getElementById("subBreakByPlan").checked;

  currentSubFiltered = rawSubEvents.filter(s => {
    if (aVal && s.account !== aVal) return false;
    if (yVal && s.year !== yVal) return false;
    if (cVal && s.coordinator !== cVal) return false;
    if (sVal && s.subscription !== sVal) return false;
    if (q) {
      const hay = `${s.account} ${s.customer_id} ${s.customer_name} ${s.coordinator} ${s.subscription} ${s.email}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const matchedPatientsCount = rawPatients.filter(p => {
    if (aVal && p.account !== aVal) return false;
    if (yVal && p.year !== yVal) return false;
    if (cVal && p.coordinator !== cVal) return false;
    return true;
  }).length;

  const uniqueCustomers = new Set(currentSubFiltered.map(s => `${s.account}:${s.customer_id}`)).size;
  const totalSubs = currentSubFiltered.length;
  const coordCount = new Set(currentSubFiltered.map(s => s.coordinator)).size;
  const planCount = new Set(currentSubFiltered.map(s => s.subscription)).size;

  document.getElementById("subKpiArea").innerHTML = `
    <div class="kpi-card">
      <div class="label">Suscriptores únicos</div>
      <div class="val">${uniqueCustomers.toLocaleString("es-ES")}</div>
      <div class="sub">De ${matchedPatientsCount.toLocaleString("es-ES")} pacientes registrados</div>
    </div>
    <div class="kpi-card"><div class="label">Suscripciones creadas</div><div class="val">${totalSubs.toLocaleString("es-ES")}</div></div>
    <div class="kpi-card"><div class="label">Coordinadores</div><div class="val">${coordCount}</div></div>
    <div class="kpi-card"><div class="label">Tipos de suscripción</div><div class="val">${planCount}</div></div>
  `;

  document.getElementById("subTotalBadge").innerText =
    `Únicos: ${uniqueCustomers.toLocaleString("es-ES")} · Suscripciones: ${totalSubs.toLocaleString("es-ES")}`;

  const map = new Map();
  currentSubFiltered.forEach(s => {
    const key = breakByPlan ? `${s.year_month}|||${s.coordinator}|||${s.subscription}` : `${s.year_month}|||${s.coordinator}`;
    if (!map.has(key)) {
      map.set(key, {
        year: s.year, month: s.month, year_month: s.year_month, coordinator: s.coordinator,
        subscription: breakByPlan ? s.subscription : "", custSet: new Set(), subCount: 0,
      });
    }
    const item = map.get(key);
    item.custSet.add(`${s.account}:${s.customer_id}`);
    item.subCount += 1;
  });

  currentSuscriptoresRows = Array.from(map.values()).map(item => ({
    year: item.year, month: item.month, year_month: item.year_month, coordinator: item.coordinator,
    subscription: item.subscription, unique_subscribers: item.custSet.size, count: item.subCount,
  })).sort((a, b) => {
    if (a.year_month !== b.year_month) return b.year_month.localeCompare(a.year_month);
    if (b.unique_subscribers !== a.unique_subscribers) return b.unique_subscribers - a.unique_subscribers;
    return a.coordinator.localeCompare(b.coordinator, "es");
  });

  const thead = document.querySelector("#SuscriptoresTable thead");
  const tbody = document.querySelector("#SuscriptoresTable tbody");

  if (breakByPlan) {
    thead.innerHTML = `
      <tr>
        <th onclick="sortHtmlTable('SuscriptoresTable', 0, false)">Año</th>
        <th onclick="sortHtmlTable('SuscriptoresTable', 1, false)">Mes</th>
        <th onclick="sortHtmlTable('SuscriptoresTable', 2, false)">Año-Mes</th>
        <th onclick="sortHtmlTable('SuscriptoresTable', 3, false)">Coordinador</th>
        <th onclick="sortHtmlTable('SuscriptoresTable', 4, false)">Contenido de suscripción</th>
        <th class="num" onclick="sortHtmlTable('SuscriptoresTable', 5, true)">Únicos</th>
        <th class="num" onclick="sortHtmlTable('SuscriptoresTable', 6, true)">Suscripciones</th>
      </tr>
    `;
    tbody.innerHTML = currentSuscriptoresRows.length ? currentSuscriptoresRows.map(r => `
      <tr>
        <td>${escapeHtml(r.year)}</td>
        <td>${escapeHtml(r.month)}</td>
        <td><b>${escapeHtml(r.year_month)}</b></td>
        <td><span class="badge">${escapeHtml(r.coordinator)}</span></td>
        <td>${renderSubBadge(r.subscription)}</td>
        <td class="num" data-num="${r.unique_subscribers}"><b>${r.unique_subscribers.toLocaleString("es-ES")}</b></td>
        <td class="num" data-num="${r.count}">${r.count.toLocaleString("es-ES")}</td>
      </tr>
    `).join("") : `<tr><td colspan="7" style="text-align:center; color:var(--muted); padding:32px;">Sin suscriptores en el rango seleccionado.</td></tr>`;
  } else {
    thead.innerHTML = `
      <tr>
        <th onclick="sortHtmlTable('SuscriptoresTable', 0, false)">Año</th>
        <th onclick="sortHtmlTable('SuscriptoresTable', 1, false)">Mes</th>
        <th onclick="sortHtmlTable('SuscriptoresTable', 2, false)">Año-Mes</th>
        <th onclick="sortHtmlTable('SuscriptoresTable', 3, false)">Coordinador</th>
        <th class="num" onclick="sortHtmlTable('SuscriptoresTable', 4, true)">Únicos</th>
        <th class="num" onclick="sortHtmlTable('SuscriptoresTable', 5, true)">Suscripciones</th>
      </tr>
    `;
    tbody.innerHTML = currentSuscriptoresRows.length ? currentSuscriptoresRows.map(r => `
      <tr>
        <td>${escapeHtml(r.year)}</td>
        <td>${escapeHtml(r.month)}</td>
        <td><b>${escapeHtml(r.year_month)}</b></td>
        <td><span class="badge">${escapeHtml(r.coordinator)}</span></td>
        <td class="num" data-num="${r.unique_subscribers}"><b>${r.unique_subscribers.toLocaleString("es-ES")}</b></td>
        <td class="num" data-num="${r.count}">${r.count.toLocaleString("es-ES")}</td>
      </tr>
    `).join("") : `<tr><td colspan="6" style="text-align:center; color:var(--muted); padding:32px;">Sin suscriptores en el rango seleccionado.</td></tr>`;
  }

  document.getElementById("subDetailTitle").innerText =
    `Detalle de suscriptores (${currentSubFiltered.length})`;
  const detailBody = document.querySelector("#SuscriptoresDetailTable tbody");
  detailBody.innerHTML = currentSubFiltered.length ? currentSubFiltered.map(s => `
    <tr>
      <td>${renderAccountBadge(s.account)}</td>
      <td><code>${escapeHtml(s.customer_id)}</code></td>
      <td><b>${escapeHtml(s.customer_name)}</b></td>
      <td><span class="badge">${escapeHtml(s.coordinator)}</span></td>
      <td>${renderSubBadge(s.subscription)}</td>
      <td><code>${escapeHtml(s.status)}</code></td>
      <td>${escapeHtml(s.created_str)}</td>
      <td>${escapeHtml(s.sub_created_str || "")}</td>
    </tr>
  `).join("") : `<tr><td colspan="8" style="text-align:center; color:var(--muted); padding:32px;">Sin registros para mostrar.</td></tr>`;

  renderSubChart();
  setTimeout(resizeFrame, 30);
}

function renderSubChart() {
  if (typeof Chart === "undefined") return;
  const metric = document.getElementById("subChartMetric")?.value || "unique";
  document.getElementById("subChartTitle").innerText =
    metric === "unique"
      ? "Nuevos suscriptores únicos por mes y plan"
      : "Suscripciones creadas por mes y plan";

  const ymSet = new Set();
  const subSet = new Set();
  const agg = new Map();

  currentSubFiltered.forEach(s => {
    ymSet.add(s.year_month);
    subSet.add(s.subscription);
    const key = `${s.year_month}|||${s.subscription}`;
    if (!agg.has(key)) {
      agg.set(key, { custSet: new Set(), count: 0 });
    }
    const entry = agg.get(key);
    entry.custSet.add(`${s.account}:${s.customer_id}`);
    entry.count += 1;
  });

  const months = Array.from(ymSet).sort();
  const subs = Array.from(subSet).sort((a, b) => a.localeCompare(b, "es"));

  const datasets = subs.map((sub, idx) => {
    const color = subColorMap[sub]?.chart || PALETTE[idx % PALETTE.length];
    return {
      label: sub,
      data: months.map(ym => {
        const entry = agg.get(`${ym}|||${sub}`);
        if (!entry) return 0;
        return metric === "unique" ? entry.custSet.size : entry.count;
      }),
      borderColor: color,
      backgroundColor: color,
      borderWidth: 2,
      pointRadius: 3.5,
      pointHoverRadius: 5.5,
      tension: 0.25,
      fill: false,
    };
  });

  if (chartSubInst) chartSubInst.destroy();
  chartSubInst = new Chart(document.getElementById("chartSubLine"), {
    type: "line",
    data: { labels: months, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      scales: {
        x: { grid: { display: false } },
        y: { beginAtZero: true, border: { display: false }, grid: { color: "#f1f5f9" }, ticks: { precision: 0 } },
      },
      plugins: {
        legend: { position: "bottom", labels: { boxWidth: 10, usePointStyle: true, pointStyle: "circle", padding: 14, font: { size: 11.5 } } },
      },
    },
  });
}

/* ==================== PÁGINA 3: PAGOS ==================== */
function populatePayFilterOptions() {
  const accSet = new Set(), yearSet = new Set(), coordSet = new Set(), subSet = new Set();
  rawPaymentEvents.forEach(p => {
    accSet.add(p.account); yearSet.add(p.year); coordSet.add(p.coordinator); subSet.add(p.subscription);
  });
  fillSelect("payFilterAccount", "Todas las clínicas (SDB + PDB)", Array.from(accSet).sort((a, b) => a.localeCompare(b, "es")));
  fillSelect("payFilterYear", "Todos los años", Array.from(yearSet).sort().reverse(), y => `Año ${y}`);
  fillSelect("payFilterCoord", "Todos los coordinadores", Array.from(coordSet).sort((a, b) => a.localeCompare(b, "es")));
  fillSelect("payFilterSub", "Todas las suscripciones", Array.from(subSet).sort((a, b) => a.localeCompare(b, "es")));
}

function resetPayFilters() {
  document.getElementById("payFilterAccount").value = "";
  document.getElementById("payFilterYear").value = "";
  document.getElementById("payFilterCoord").value = "";
  document.getElementById("payFilterSub").value = "";
  document.getElementById("payFilterMode").value = "all";
  document.getElementById("payFilterSearch").value = "";
  applyPayFilters();
}

function applyPayFilters() {
  const aVal = document.getElementById("payFilterAccount").value;
  const yVal = document.getElementById("payFilterYear").value;
  const cVal = document.getElementById("payFilterCoord").value;
  const sVal = document.getElementById("payFilterSub").value;
  const modeVal = document.getElementById("payFilterMode").value;
  const q = document.getElementById("payFilterSearch").value.trim().toLowerCase();

  currentPayFiltered = rawPaymentEvents.filter(p => {
    if (aVal && p.account !== aVal) return false;
    if (yVal && p.year !== yVal) return false;
    if (cVal && p.coordinator !== cVal) return false;
    if (sVal && p.subscription !== sVal) return false;
    if (modeVal === "sub_only" && !p.is_sub_payment) return false;
    if (q) {
      const hay = `${p.account} ${p.charge_id} ${p.customer_id} ${p.customer_name} ${p.coordinator} ${p.subscription} ${p.email}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const totalsByCur = {}, uniquePayers = new Set(), uniqueCharges = new Set(), map = new Map();
  currentPayFiltered.forEach(p => {
    totalsByCur[p.currency] = (totalsByCur[p.currency] || 0) + p.amount;
    uniquePayers.add(`${p.account}:${p.customer_id}`);
    uniqueCharges.add(`${p.account}:${p.charge_id}`);

    const key = `${p.year_month}|||${p.coordinator}|||${p.subscription}|||${p.currency}`;
    if (!map.has(key)) {
      map.set(key, {
        year: p.year, month: p.month, year_month: p.year_month, coordinator: p.coordinator,
        subscription: p.subscription, currency: p.currency, payerSet: new Set(), chargeSet: new Set(), amount: 0,
      });
    }
    const item = map.get(key);
    item.payerSet.add(`${p.account}:${p.customer_id}`);
    item.chargeSet.add(`${p.account}:${p.charge_id}`);
    item.amount += p.amount;
  });

  currentPagosRows = Array.from(map.values()).map(item => ({
    year: item.year, month: item.month, year_month: item.year_month, coordinator: item.coordinator,
    subscription: item.subscription, currency: item.currency, payers: item.payerSet.size,
    pay_count: item.chargeSet.size, amount: item.amount,
  })).sort((a, b) => {
    if (a.year_month !== b.year_month) return b.year_month.localeCompare(a.year_month);
    if (b.amount !== a.amount) return b.amount - a.amount;
    return a.coordinator.localeCompare(b.coordinator, "es");
  });

  const curEntries = Object.entries(totalsByCur);
  const totalText = curEntries.length ? curEntries.map(([c, v]) => `${fmtNum(v)} ${c}`).join(" | ") : "0,00";

  document.getElementById("payKpiArea").innerHTML = `
    <div class="kpi-card"><div class="label">Importe total pagado</div><div class="val">${escapeHtml(totalText)}</div></div>
    <div class="kpi-card"><div class="label">Pagadores únicos</div><div class="val">${uniquePayers.size.toLocaleString("es-ES")}</div></div>
    <div class="kpi-card"><div class="label">Pagos realizados</div><div class="val">${uniqueCharges.size.toLocaleString("es-ES")}</div></div>
    <div class="kpi-card"><div class="label">Coordinadores</div><div class="val">${new Set(currentPayFiltered.map(p => p.coordinator)).size}</div></div>
  `;

  document.getElementById("payTotalBadge").innerText = `Total depositado: ${totalText}`;

  const tbody = document.querySelector("#pagosTable tbody");
  tbody.innerHTML = currentPagosRows.length ? currentPagosRows.map(r => `
    <tr>
      <td>${escapeHtml(r.year)}</td>
      <td>${escapeHtml(r.month)}</td>
      <td><b>${escapeHtml(r.year_month)}</b></td>
      <td><span class="badge">${escapeHtml(r.coordinator)}</span></td>
      <td>${renderSubBadge(r.subscription)}</td>
      <td class="num" data-num="${r.payers}">${r.payers.toLocaleString("es-ES")}</td>
      <td class="num" data-num="${r.pay_count}">${r.pay_count.toLocaleString("es-ES")}</td>
      <td class="num" data-num="${r.amount.toFixed(2)}"><b>${fmtNum(r.amount)}</b></td>
      <td>${escapeHtml(r.currency)}</td>
    </tr>
  `).join("") : `<tr><td colspan="9" style="text-align:center; color:var(--muted); padding:32px;">Sin pagos en el rango seleccionado.</td></tr>`;

  document.getElementById("payDetailTitle").innerText =
    `Detalle de pagos (${currentPayFiltered.length})`;
  const detailBody = document.querySelector("#pagosDetailTable tbody");
  detailBody.innerHTML = currentPayFiltered.length ? currentPayFiltered.map(p => `
    <tr>
      <td>${renderAccountBadge(p.account)}</td>
      <td><code>${escapeHtml(p.charge_id)}</code></td>
      <td><b>${escapeHtml(p.customer_name)}</b></td>
      <td><span class="badge">${escapeHtml(p.coordinator)}</span></td>
      <td>${renderSubBadge(p.subscription)}</td>
      <td>${escapeHtml(p.source)}</td>
      <td>${escapeHtml(p.created_str)}</td>
      <td class="num" data-num="${p.amount.toFixed(2)}"><b>${fmtNum(p.amount)}</b></td>
      <td>${escapeHtml(p.currency)}</td>
    </tr>
  `).join("") : `<tr><td colspan="9" style="text-align:center; color:var(--muted); padding:32px;">Sin pagos para mostrar.</td></tr>`;

  renderPayChart();
  setTimeout(resizeFrame, 30);
}

function renderPayChart() {
  if (typeof Chart === "undefined") return;
  const metric = document.getElementById("payChartMetric")?.value || "amount";
  const titleMap = {
    amount: "Importe pagado por mes y suscripción",
    payers: "Pagadores únicos por mes y suscripción",
    count: "N.º de pagos por mes y suscripción",
  };
  document.getElementById("payChartTitle").innerText = titleMap[metric];

  const ymSet = new Set();
  const subSet = new Set();
  const curSet = new Set();
  const agg = new Map();

  currentPayFiltered.forEach(p => {
    ymSet.add(p.year_month);
    subSet.add(p.subscription);
    curSet.add(p.currency);
    const key = `${p.year_month}|||${p.subscription}`;
    if (!agg.has(key)) {
      agg.set(key, { amount: 0, payerSet: new Set(), chargeSet: new Set() });
    }
    const entry = agg.get(key);
    entry.amount += p.amount;
    entry.payerSet.add(`${p.account}:${p.customer_id}`);
    entry.chargeSet.add(`${p.account}:${p.charge_id}`);
  });

  const months = Array.from(ymSet).sort();
  const subs = Array.from(subSet).sort((a, b) => a.localeCompare(b, "es"));
  const curSuffix = curSet.size === 1 ? ` ${Array.from(curSet)[0]}` : "";

  const datasets = subs.map((sub, idx) => {
    const color = subColorMap[sub]?.chart || PALETTE[idx % PALETTE.length];
    return {
      label: sub,
      data: months.map(ym => {
        const entry = agg.get(`${ym}|||${sub}`);
        if (!entry) return 0;
        if (metric === "amount") return Number(entry.amount.toFixed(2));
        if (metric === "payers") return entry.payerSet.size;
        return entry.chargeSet.size;
      }),
      borderColor: color,
      backgroundColor: color,
      borderWidth: 2,
      pointRadius: 3.5,
      pointHoverRadius: 5.5,
      tension: 0.25,
      fill: false,
    };
  });

  if (chartPayInst) chartPayInst.destroy();
  chartPayInst = new Chart(document.getElementById("chartPayLine"), {
    type: "line",
    data: { labels: months, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      scales: {
        x: { grid: { display: false } },
        y: {
          beginAtZero: true,
          border: { display: false },
          grid: { color: "#f1f5f9" },
          ticks: metric === "amount" ? {} : { precision: 0 },
        },
      },
      plugins: {
        legend: { position: "bottom", labels: { boxWidth: 10, usePointStyle: true, pointStyle: "circle", padding: 14, font: { size: 11.5 } } },
        tooltip: {
          callbacks: {
            label: ctx => {
              const val = ctx.parsed.y;
              if (metric === "amount") {
                return `${ctx.dataset.label}: ${fmtNum(val)}${curSuffix}`;
              }
              return `${ctx.dataset.label}: ${val.toLocaleString("es-ES")}`;
            },
          },
        },
      },
    },
  });
}

/* ==================== ORDENAMIENTO Y EXPORTACIÓN CSV ==================== */
let tableSortState = {};
function sortHtmlTable(tableId, colIdx, isNum) {
  const tbody = document.querySelector(`#${tableId} tbody`);
  const rows = Array.from(tbody.querySelectorAll("tr"));
  if (rows.length <= 1 && rows[0]?.children.length === 1) return;

  const key = `${tableId}_${colIdx}`;
  tableSortState[key] = !tableSortState[key];
  const asc = tableSortState[key];

  rows.sort((a, b) => {
    const cA = a.children[colIdx], cB = b.children[colIdx];
    if (!cA || !cB) return 0;
    if (isNum) {
      const vA = parseFloat(cA.getAttribute("data-num") || "0");
      const vB = parseFloat(cB.getAttribute("data-num") || "0");
      return asc ? vA - vB : vB - vA;
    }
    return asc ? cA.innerText.localeCompare(cB.innerText, "es") : cB.innerText.localeCompare(cA.innerText, "es");
  });
  rows.forEach(r => tbody.appendChild(r));
}

function downloadCsv(filename, headers, rows) {
  const escapeCell = v => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const lines = [headers.map(escapeCell).join(",")];
  rows.forEach(r => lines.push(r.map(escapeCell).join(",")));
  const blob = new Blob(["\uFEFF" + lines.join("\r\n")], { type: "text/csv;charset=utf-8;" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(link.href);
}

function exportMainSummaryCsv() {
  const headers = ["Año", "Mes", "Año-Mes", "Coordinador", "Suscripción", "Nuevos pacientes", "Pacientes con pago", "Conversión (%)", "N.º de pagos", "Importe total pagado"];
  const rows = currentSummaryRows.map(r => [
    r.year, r.month, r.year_month, r.coordinator, r.subscription, r.new_users, r.paid_users,
    r.new_users ? (r.paid_users / r.new_users * 100).toFixed(1) : "0.0", r.pay_count, r.total_amount.toFixed(2)
  ]);
  downloadCsv("Resumen_SaludDentalBlanco_Mensual.csv", headers, rows);
}
function exportRankCoordCsv() {
  const headers = ["Coordinador", "Total nuevos pacientes", "Pacientes con pago", "Conversión (%)", "N.º total de pagos", "Importe total pagado"];
  const rows = currentRankCoordRows.map(r => [
    r.name, r.new_users, r.paid_users, r.new_users ? (r.paid_users / r.new_users * 100).toFixed(1) : "0.0",
    r.pay_count, r.total_amount.toFixed(2)
  ]);
  downloadCsv("Ranking_Coordinadores_SDB_PDB.csv", headers, rows);
}
function exportRankSubCsv() {
  const headers = ["Suscripción", "Total nuevos pacientes", "Pacientes con pago", "Conversión (%)", "N.º total de pagos", "Importe total pagado"];
  const rows = currentRankSubRows.map(r => [
    r.name, r.new_users, r.paid_users, r.new_users ? (r.paid_users / r.new_users * 100).toFixed(1) : "0.0",
    r.pay_count, r.total_amount.toFixed(2)
  ]);
  downloadCsv("Ranking_Suscripciones_SDB_PDB.csv", headers, rows);
}
function exportPatientsCsv() {
  const headers = ["Cuenta Stripe", "ID de paciente", "Nombre", "Coordinador", "Suscripción", "Email", "Fecha de registro", "N.º de pagos", "Importe total pagado", "Moneda"];
  const rows = currentFiltered.map(p => [
    p.account, p.id, p.name, p.coordinator, p.subscription, p.email, p.created_str, p.pay_count, p.total_amount.toFixed(2), p.currency
  ]);
  downloadCsv("Detalle_Pacientes_SDB_PDB.csv", headers, rows);
}
function exportSuscriptoresCsv() {
  const breakByPlan = document.getElementById("subBreakByPlan").checked;
  if (breakByPlan) {
    const headers = ["Año", "Mes", "Año-Mes", "Coordinador", "Contenido de suscripción", "Suscriptores únicos", "Suscripciones creadas"];
    const rows = currentSuscriptoresRows.map(r => [r.year, r.month, r.year_month, r.coordinator, r.subscription, r.unique_subscribers, r.count]);
    downloadCsv("Suscriptores_Resumen_Por_Plan.csv", headers, rows);
  } else {
    const headers = ["Año", "Mes", "Año-Mes", "Coordinador", "Suscriptores únicos", "Suscripciones creadas"];
    const rows = currentSuscriptoresRows.map(r => [r.year, r.month, r.year_month, r.coordinator, r.unique_subscribers, r.count]);
    downloadCsv("Suscriptores_Resumen_Por_Coordinador.csv", headers, rows);
  }
}
function exportSuscriptoresDetailCsv() {
  const headers = ["Cuenta", "ID Paciente", "Nombre", "Email", "Coordinador", "Contenido de suscripción", "Estado", "Fecha registro cliente", "Fecha suscripción"];
  const rows = currentSubFiltered.map(s => [
    s.account, s.customer_id, s.customer_name, s.email, s.coordinator, s.subscription, s.status, s.created_str, s.sub_created_str || ""
  ]);
  downloadCsv("Suscriptores_Detalle.csv", headers, rows);
}
function exportPagosCsv() {
  const headers = ["Año", "Mes", "Año-Mes", "Coordinador", "Suscripción del paciente", "Pagadores", "N.º pagos", "Importe total pagado", "Moneda"];
  const rows = currentPagosRows.map(r => [
    r.year, r.month, r.year_month, r.coordinator, r.subscription, r.payers, r.pay_count, r.amount.toFixed(2), r.currency
  ]);
  downloadCsv("Pagos_Resumen_Por_Coordinador_y_Suscripcion.csv", headers, rows);
}
function exportPagosDetailCsv() {
  const headers = ["Cuenta", "ID Pago", "ID Paciente", "Paciente", "Email", "Coordinador", "Suscripción", "Origen", "Fecha de pago", "Importe", "Moneda"];
  const rows = currentPayFiltered.map(p => [
    p.account, p.charge_id, p.customer_id, p.customer_name, p.email, p.coordinator, p.subscription, p.source, p.created_str, p.amount.toFixed(2), p.currency
  ]);
  downloadCsv("Pagos_Detalle.csv", headers, rows);
}

(function init() {
  const accList = (BOOT_DATA.accounts || []).join(" + ");
  document.getElementById("metaInfo").innerText =
    `${accList} · ${BOOT_DATA.range_label} (${BOOT_DATA.tz_label}) · General: ${rawPatients.length} | Suscriptores: ${rawSubEvents.length} | Pagos: ${rawPaymentEvents.length} (Omitidos: ${BOOT_DATA.skipped_no_coord})`;
  document.getElementById("syncInfo").innerText =
    `${BOOT_DATA.sync_label} · ${BOOT_DATA.storage_mode} · ${BOOT_DATA.synced_at}`;

  buildSubColorMap();
  populateFilterOptions();
  populateSubFilterOptions();
  populatePayFilterOptions();

  applyInteractiveFilters();
  applySubFilters();
  applyPayFilters();

  if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(resizeFrame).observe(document.getElementById("hybridRoot"));
  }
  setTimeout(resizeFrame, 120);
})();
</script>
</body>
</html>"""


def set_date_preset(preset_type: str):
    now = date.today()
    if preset_type == "all":
        st.session_state["start_date_input"] = None
        st.session_state["end_date_input"] = None
    elif preset_type == "thisMonth":
        st.session_state["start_date_input"] = now.replace(day=1)
        st.session_state["end_date_input"] = now
    elif preset_type == "lastMonth":
        first_this = now.replace(day=1)
        last_prev = first_this - timedelta(days=1)
        st.session_state["start_date_input"] = last_prev.replace(day=1)
        st.session_state["end_date_input"] = last_prev
    elif preset_type == "thisYear":
        st.session_state["start_date_input"] = date(now.year, 1, 1)
        st.session_state["end_date_input"] = now
    elif preset_type == "last90":
        st.session_state["start_date_input"] = now - timedelta(days=89)
        st.session_state["end_date_input"] = now


def render_stripe_panel():
    sdb_key = get_secret("SDB_API_KEY")
    pdb_key = get_secret("PDB_API_KEY")
    if not sdb_key and not pdb_key:
        st.warning(
            "No se han configurado las claves de Stripe. "
            "En Streamlit Community Cloud ve a Settings -> Secrets y añade `SDB_API_KEY` y `PDB_API_KEY`."
        )
        return

    if "start_date_input" not in st.session_state:
        st.session_state["start_date_input"] = None
    if "end_date_input" not in st.session_state:
        st.session_state["end_date_input"] = None
    if "has_queried" not in st.session_state:
        st.session_state["has_queried"] = False

    with st.container(border=True):
        q1, q2, q3, q4, q5, q6 = st.columns([1.1, 1.1, 1.25, 0.95, 0.9, 0.9])
        with q1:
            s_val = st.date_input("Desde (sin límite)", key="start_date_input")
        with q2:
            e_val = st.date_input("Hasta (sin límite)", key="end_date_input")
        with q3:
            tz_choice = st.selectbox("Zona horaria", ["España (CET/CEST)", "UTC (Stripe)"])
            tz_mode = "utc" if tz_choice.startswith("UTC") else "madrid"
        with q4:
            st.markdown("<div style='height:25px;'></div>", unsafe_allow_html=True)
            do_query = st.button("Consultar", type="primary", use_container_width=True)
        with q5:
            st.markdown("<div style='height:25px;'></div>", unsafe_allow_html=True)
            if st.button("Actualizar", use_container_width=True, help="Sincronizar novedades recientes (Events API <= 29 días)"):
                st.cache_data.clear()
                st.session_state["has_queried"] = True
                st.rerun()
        with q6:
            st.markdown("<div style='height:25px;'></div>", unsafe_allow_html=True)
            if st.button("Reconstruir", use_container_width=True, help="Borrar caché persistida y volver a descargar todo desde cero"):
                st.session_state["force_full_rebuild"] = True
                st.session_state["has_queried"] = True
                st.rerun()

        pr_lbl, pr1, pr2, pr3, pr4, pr5, _ = st.columns([0.8, 0.9, 0.9, 0.9, 0.9, 0.9, 2.5])
        with pr_lbl:
            st.markdown("<div style='padding-top:9px; font-size:11.5px; color:#64748b; font-weight:600; text-transform:uppercase; letter-spacing:0.03em;'>Rango:</div>", unsafe_allow_html=True)
        with pr1:
            st.button("Todo", on_click=set_date_preset, args=("all",), use_container_width=True)
        with pr2:
            st.button("Este mes", on_click=set_date_preset, args=("thisMonth",), use_container_width=True)
        with pr3:
            st.button("Mes ant.", on_click=set_date_preset, args=("lastMonth",), use_container_width=True)
        with pr4:
            st.button("Este año", on_click=set_date_preset, args=("thisYear",), use_container_width=True)
        with pr5:
            st.button("90 días", on_click=set_date_preset, args=("last90",), use_container_width=True)

        with st.expander("Opciones avanzadas de cálculo", expanded=False):
            chk1, chk2, chk3, chk4 = st.columns(4)
            with chk1:
                only_in_range = st.checkbox("Solo pagos en el rango (General)", value=True)
            with chk2:
                deduct_refunds = st.checkbox("Ingresos netos (descontar reembolsos)", value=True)
            with chk3:
                exclude_refunded = st.checkbox("Excluir pagos totalmente reembolsados", value=True)
            with chk4:
                exclude_incomplete_subs = st.checkbox("Excluir suscripciones fallidas/incompletas", value=True)

        if do_query:
            st.session_state["has_queried"] = True

    if not st.session_state["has_queried"]:
        with st.container(border=True):
            st.markdown(
                """
                <div style="text-align:center; padding:36px 20px 18px;">
                    <h2 style="margin:0 0 8px 0; font-size:19px; font-weight:700; color:#0f172a;">
                        Panel unificado de suscripciones y cobros (Stripe)
                    </h2>
                    <p style="margin:0 auto; max-width:520px; font-size:14px; color:#64748b; line-height:1.5;">
                        Combina automáticamente las cuentas <b>SDB</b> y <b>PDB</b> para analizar pacientes, altas de suscripción y facturación. Tras la primera consulta, cualquier cambio de filtro es instantáneo.
                    </p>
                </div>
                """,
                unsafe_allow_html=True,
            )
            _, c_cta, _ = st.columns([2, 1, 2])
            with c_cta:
                if st.button("Iniciar consulta", type="primary", use_container_width=True, key="welcome_cta"):
                    st.session_state["has_queried"] = True
                    st.rerun()
            st.markdown("<div style='height:14px;'></div>", unsafe_allow_html=True)
        return

    s_obj = s_val[0] if isinstance(s_val, (tuple, list)) and s_val else s_val
    e_obj = e_val[0] if isinstance(e_val, (tuple, list)) and e_val else e_val
    start_str = s_obj.strftime("%Y-%m-%d") if isinstance(s_obj, date) else ""
    end_str = e_obj.strftime("%Y-%m-%d") if isinstance(e_obj, date) else ""

    if st.session_state.pop("force_full_rebuild", False):
        st.cache_data.clear()
        _delete_persisted_store()

    try:
        with st.spinner("Sincronizando datos de Stripe (SDB y PDB)..."):
            snapshots, acc_names, sync_meta = load_or_sync_raw_snapshots(sdb_key, pdb_key)

        patients, sub_events, payment_events, skipped_no_coord = build_dashboard_dataset(
            snapshots,
            start_str,
            end_str,
            only_in_range,
            deduct_refunds,
            exclude_refunded,
            exclude_incomplete_subs,
            tz_mode,
        )
    except Exception as e:
        st.error(f"Error: {str(e)}")
        return

    payload = {
        "patients": patients,
        "sub_events": sub_events,
        "payment_events": payment_events,
        "skipped_no_coord": skipped_no_coord,
        "accounts": acc_names,
        "synced_at": sync_meta["synced_at"],
        "sync_label": sync_meta["sync_label"],
        "storage_mode": sync_meta["storage_mode"],
        "range_label": f"{start_str or 'Inicio'} -> {end_str or 'Hoy'}",
        "tz_label": "UTC" if tz_mode == "utc" else "España",
    }
    payload_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    rendered_html = HYBRID_HTML_TEMPLATE.replace("__HYBRID_DATA_JSON__", payload_json)

    components.html(rendered_html, height=1380, scrolling=True)