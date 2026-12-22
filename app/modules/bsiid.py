"""Endpoint read-only BSI.ID E-KTM (beta global, flag BSIID_ENABLED).

Semua data diambil dari halaman HTML BSI.ID memakai sesi kredensial kanonis
per NIM; tidak ada endpoint write.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from app.bsiid_client import BsiidError, BsiidRelinkRequired, bsiid_client
from app.bsiid_parser import (
    parse_billing,
    parse_fees,
    parse_inbox,
    parse_kip,
    parse_payments,
    parse_profile,
    parse_wallet,
)
from app.config import settings
from app.deps import require_bsiid_creds, require_bsiid_enabled
from app.envelope import error_response
from app.router_helper import cached_endpoint

logger = logging.getLogger("app.bsiid")

router = APIRouter(
    prefix="/v1/bsiid",
    tags=["BSI.ID"],
    dependencies=[Depends(require_bsiid_enabled)],
)


def _relink_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=error_response(
            code="BSIID_RELINK_REQUIRED",
            message="Kredensial BSI.ID perlu ditautkan ulang di Sesi & Keamanan.",
            module="bsiid",
        ),
    )


async def _call_page(nim: str, password: str, path: str) -> str:
    try:
        return await bsiid_client.fetch_page(nim, password, path)
    except BsiidRelinkRequired as err:
        raise _relink_error() from err
    except BsiidError as err:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="UPSTREAM_ERROR",
                message="BSI.ID sedang tidak bisa dihubungi atau format halamannya berubah. Coba lagi sebentar.",
                module="bsiid",
            ),
        ) from err


async def _cached(nim: str, name: str, fetch, parse):
    return await cached_endpoint(
        module="bsiid",
        name=name,
        fetch=fetch,
        parse=parse,
        ttl=settings.BSIID_TTL,
        cache_params={"nim": nim},
    )


@router.get("/profile")
async def get_bsiid_profile(creds: tuple[str, str] = Depends(require_bsiid_creds)):
    nim, password = creds
    return await _cached(
        nim,
        "profile",
        lambda: _call_page(nim, password, "mahasiswa/profile"),
        parse_profile,
    )


@router.get("/billing")
async def get_bsiid_billing(creds: tuple[str, str] = Depends(require_bsiid_creds)):
    nim, password = creds

    async def fetch() -> dict[str, Any]:
        main_html = await _call_page(nim, password, "mahasiswa/bsipay_main/baku_kuliah_v2")
        kip_html = None
        try:
            kip_html = await _call_page(nim, password, "mahasiswa/bsipay_main/baku_kip")
        except HTTPException as err:
            if err.status_code == status.HTTP_409_CONFLICT:
                raise
            logger.warning("Halaman KIP BSI.ID gagal diambil untuk %s: HTTP %s", nim, err.status_code)
        return {"main": main_html, "kip": kip_html}

    def parse(payload: dict[str, Any]) -> dict[str, Any]:
        data = parse_billing(payload["main"])
        data["kip"] = parse_kip(payload["kip"]) if payload["kip"] else None
        return data

    return await _cached(nim, "billing", fetch, parse)


@router.get("/payments")
async def get_bsiid_payments(creds: tuple[str, str] = Depends(require_bsiid_creds)):
    nim, password = creds

    def parse(html: str) -> dict[str, Any]:
        return {"items": parse_payments(html)}

    return await _cached(
        nim,
        "payments",
        lambda: _call_page(nim, password, "mahasiswa/riwayat_bayar"),
        parse,
    )


@router.get("/fees")
async def get_bsiid_fees(creds: tuple[str, str] = Depends(require_bsiid_creds)):
    nim, password = creds
    return await _cached(
        nim,
        "fees",
        lambda: _call_page(nim, password, "mahasiswa/bsipay/info_bayar"),
        parse_fees,
    )


@router.get("/wallet")
async def get_bsiid_wallet(creds: tuple[str, str] = Depends(require_bsiid_creds)):
    nim, password = creds

    async def fetch() -> dict[str, Any]:
        main_html = await _call_page(nim, password, "bsipay_main")
        inbox_html = None
        billing_html = None
        try:
            inbox_html = await _call_page(nim, password, "bsipay_main/inboxnya")
        except HTTPException as err:
            if err.status_code == status.HTTP_409_CONFLICT:
                raise
            logger.warning("Inbox BSI.ID gagal diambil untuk %s: HTTP %s", nim, err.status_code)
        try:
            billing_html = await _call_page(nim, password, "mahasiswa/bsipay_main/baku_kuliah_v2")
        except HTTPException as err:
            if err.status_code == status.HTTP_409_CONFLICT:
                raise
            logger.warning("Saldo UBSI gagal diambil untuk %s: HTTP %s", nim, err.status_code)
        return {"main": main_html, "inbox": inbox_html, "billing": billing_html}

    def parse(payload: dict[str, Any]) -> dict[str, Any]:
        data = parse_wallet(payload["main"])
        data["inbox"] = parse_inbox(payload["inbox"]) if payload["inbox"] else None
        if data.get("saldo_ubsi") is None and payload["billing"]:
            data["saldo_ubsi"] = parse_billing(payload["billing"]).get("saldo_ubsi")
        return data

    return await _cached(nim, "wallet", fetch, parse)
