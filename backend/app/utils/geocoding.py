"""双模式逆地理编码：配置 AMAP_KEY 时优先高德，否则降级免 Key 的 OSM Nominatim。"""
from dataclasses import dataclass
import logging
import httpx

from app.core.config import settings
from app.utils.coords import wgs84_to_gcj02

logger = logging.getLogger(__name__)

_MAX_CACHE_ENTRIES = 512
_cache: dict[tuple[str, float, float], "GeocodeResult | None"] = {}
_geocode_client: httpx.AsyncClient | None = None


@dataclass(frozen=True)
class GeocodeResult:
    location_name: str
    address: str
    city: str
    province: str


def clear_geocode_cache() -> None:
    _cache.clear()


async def _get_geocode_client() -> httpx.AsyncClient:
    global _geocode_client
    if _geocode_client is None or _geocode_client.is_closed:
        _geocode_client = httpx.AsyncClient(
            timeout=5.0,
            headers={"User-Agent": "TimelineAlbum/1.0 (self-hosted personal photo archive)"},
        )
    return _geocode_client


async def close_geocode_client() -> None:
    global _geocode_client
    if _geocode_client is not None and not _geocode_client.is_closed:
        await _geocode_client.aclose()
        _geocode_client = None


def _as_str(val) -> str:
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, list) and val:
        return str(val[0]).strip()
    return ""


async def _reverse_geocode_amap(lat: float, lng: float) -> GeocodeResult | None:
    g_lat, g_lng = wgs84_to_gcj02(lat, lng)
    client = await _get_geocode_client()
    resp = await client.get(
        "https://restapi.amap.com/v3/geocode/regeo",
        params={
            "key": settings.AMAP_KEY,
            "location": f"{g_lng:.6f},{g_lat:.6f}",
            "extensions": "all",
            "radius": 500,
        },
    )
    if resp.status_code != 200:
        return None
    data = resp.json()
    if data.get("status") != "1":
        return None
    regeo = data.get("regeocode") or {}
    comp = regeo.get("addressComponent") or {}
    province = _as_str(comp.get("province"))
    city = _as_str(comp.get("city")) or province
    district = _as_str(comp.get("district"))
    township = _as_str(comp.get("township"))
    formatted = _as_str(regeo.get("formatted_address"))

    pois = regeo.get("pois") or []
    poi_name = _as_str(pois[0].get("name")) if pois and isinstance(pois[0], dict) else ""
    location_name = poi_name or township or district or city or formatted
    if not location_name:
        return None
    return GeocodeResult(
        location_name=location_name[:200],
        address=(formatted or location_name)[:500],
        city=city[:50],
        province=province[:50],
    )


async def _reverse_geocode_osm(lat: float, lng: float) -> GeocodeResult | None:
    client = await _get_geocode_client()
    resp = await client.get(
        "https://nominatim.openstreetmap.org/reverse",
        params={
            "format": "jsonv2",
            "lat": f"{lat:.6f}",
            "lon": f"{lng:.6f}",
            "accept-language": "zh-CN,zh;q=0.9,en;q=0.5",
            "zoom": 16,
        },
    )
    if resp.status_code != 200:
        return None
    data = resp.json()
    addr = data.get("address") or {}
    province = _as_str(addr.get("state") or addr.get("province"))
    city = _as_str(
        addr.get("city")
        or addr.get("town")
        or addr.get("municipality")
        or addr.get("county")
        or province
    )
    suburb = _as_str(addr.get("suburb") or addr.get("district") or addr.get("village"))
    name = _as_str(data.get("name")) or suburb or city
    display = _as_str(data.get("display_name")) or name
    if not name:
        return None
    return GeocodeResult(
        location_name=name[:200],
        address=display[:500],
        city=city[:50],
        province=province[:50],
    )


async def reverse_geocode(lat: float, lng: float) -> GeocodeResult | None:
    provider = "amap" if settings.AMAP_KEY else ("osm" if settings.ENABLE_OSM_GEOCODE else "none")
    if provider == "none":
        return None

    cache_key = (provider, round(lat, 4), round(lng, 4))
    if cache_key in _cache:
        return _cache[cache_key]

    result: GeocodeResult | None = None
    try:
        if provider == "amap":
            result = await _reverse_geocode_amap(lat, lng)
        else:
            result = await _reverse_geocode_osm(lat, lng)
    except Exception as exc:
        logger.info("逆地理编码降级（provider=%s）: %s", provider, exc)
        return None

    if len(_cache) >= _MAX_CACHE_ENTRIES:
        _cache.clear()
    _cache[cache_key] = result
    return result


async def search_places_osm(keywords: str, city: str = "", limit: int = 10) -> list[dict]:
    """免 Key 降级地点关键词搜索（OSM Nominatim 中文优先），返回与高德 POI 一致的结构。"""
    q = f"{city.strip()} {keywords.strip()}".strip() if city.strip() else keywords.strip()
    if not q:
        return []
    client = await _get_geocode_client()
    try:
        resp = await client.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "q": q,
                "format": "jsonv2",
                "addressdetails": 1,
                "limit": max(1, min(limit, 15)),
                "accept-language": "zh-CN,zh;q=0.9,en;q=0.5",
            },
        )
        if resp.status_code != 200:
            return []
        raw_items = resp.json()
        if not isinstance(raw_items, list):
            return []
    except Exception as exc:
        logger.info("OSM 地点搜索失败（已降级返回空）: %s", exc)
        return []

    results: list[dict] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        try:
            lat = float(item["lat"])
            lng = float(item["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        addr = item.get("address") or {}
        province = _as_str(addr.get("state") or addr.get("province"))
        city_name = _as_str(
            addr.get("city")
            or addr.get("municipality")
            or addr.get("town")
            or addr.get("county")
            or province
        )
        display = _as_str(item.get("display_name"))
        name = _as_str(item.get("name")) or (display.split(",")[0].strip() if display else keywords)
        results.append(
            {
                "name": name[:200],
                "address": (display or name)[:500],
                "location": {"lng": round(lng, 6), "lat": round(lat, 6)},
                "cityname": city_name[:50],
                "pname": province[:50],
                "coord_system": "wgs84",
            }
        )
    return results
