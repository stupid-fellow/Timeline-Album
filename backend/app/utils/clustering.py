"""批量上传照片按时间（同日）与地点（邻近坐标/同名地标）自动聚类工具。"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import math
from typing import Iterable

EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """计算两组 WGS-84 经纬度之间的球面大圆距离（公里）。"""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_KM * c


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _local_day_from_utc(dt: datetime, tz_offset_minutes: int) -> str:
    """按浏览器 Date.getTimezoneOffset() 约定将 UTC 时间转为本地日历日 YYYY-MM-DD。"""
    local_dt = _ensure_utc(dt) - timedelta(minutes=tz_offset_minutes)
    return local_dt.strftime("%Y-%m-%d")


@dataclass
class ClusterInputItem:
    client_id: str
    file_name: str
    taken_at: datetime | None = None
    local_day: str | None = None
    latitude: float | None = None
    longitude: float | None = None


@dataclass
class PlannedCluster:
    cluster_id: str
    day_key: str
    happened_at: datetime
    latitude: float | None = None
    longitude: float | None = None
    has_gps: bool = False
    client_ids: list[str] = field(default_factory=list)
    location_name: str = ""
    address: str = ""
    city: str = ""
    province: str = ""
    matched_moment_id: int | None = None
    matched_moment_label: str | None = None
    _lat_sum: float = field(default=0.0, repr=False)
    _lng_sum: float = field(default=0.0, repr=False)
    _geo_count: int = field(default=0, repr=False)


def cluster_media_items(
    items: Iterable[ClusterInputItem],
    distance_threshold_km: float = 3.0,
    tz_offset_minutes: int = 0,
) -> list[PlannedCluster]:
    """将待上传媒体按“同一本地日历日 + 邻近距离”自动归类为若干时光节点簇。"""
    now_utc = datetime.now(timezone.utc)
    by_day: dict[str, list[ClusterInputItem]] = {}

    for item in items:
        if item.local_day and len(item.local_day) == 10:
            day_key = item.local_day
        elif item.taken_at is not None:
            day_key = _local_day_from_utc(item.taken_at, tz_offset_minutes)
        else:
            day_key = "unknown"
        by_day.setdefault(day_key, []).append(item)

    clusters: list[PlannedCluster] = []

    for day_key, day_items in by_day.items():
        # 同日内按拍摄时间升序排，确保每个簇的 happened_at 取最早一张且顺序稳定
        day_items.sort(
            key=lambda it: (
                it.taken_at is None,
                _ensure_utc(it.taken_at) if it.taken_at is not None else now_utc,
                it.client_id,
            )
        )

        geo_clusters: list[PlannedCluster] = []
        no_gps_items: list[ClusterInputItem] = []

        for it in day_items:
            has_coords = it.latitude is not None and it.longitude is not None
            if not has_coords:
                no_gps_items.append(it)
                continue

            lat = float(it.latitude)
            lng = float(it.longitude)
            item_dt = _ensure_utc(it.taken_at) if it.taken_at is not None else now_utc

            best_cluster: PlannedCluster | None = None
            best_dist = float("inf")
            for c in geo_clusters:
                if c.latitude is None or c.longitude is None:
                    continue
                d = haversine_km(c.latitude, c.longitude, lat, lng)
                if d <= distance_threshold_km and d < best_dist:
                    best_dist = d
                    best_cluster = c

            if best_cluster is not None:
                best_cluster.client_ids.append(it.client_id)
                best_cluster._lat_sum += lat
                best_cluster._lng_sum += lng
                best_cluster._geo_count += 1
                best_cluster.latitude = round(best_cluster._lat_sum / best_cluster._geo_count, 6)
                best_cluster.longitude = round(best_cluster._lng_sum / best_cluster._geo_count, 6)
                if item_dt < best_cluster.happened_at:
                    best_cluster.happened_at = item_dt
            else:
                geo_clusters.append(
                    PlannedCluster(
                        cluster_id="",
                        day_key=day_key,
                        happened_at=item_dt,
                        latitude=round(lat, 6),
                        longitude=round(lng, 6),
                        has_gps=True,
                        client_ids=[it.client_id],
                        _lat_sum=lat,
                        _lng_sum=lng,
                        _geo_count=1,
                    )
                )

        clusters.extend(geo_clusters)

        if no_gps_items:
            first_dt = next(
                (_ensure_utc(it.taken_at) for it in no_gps_items if it.taken_at is not None),
                now_utc,
            )
            clusters.append(
                PlannedCluster(
                    cluster_id="",
                    day_key=day_key,
                    happened_at=first_dt,
                    latitude=None,
                    longitude=None,
                    has_gps=False,
                    client_ids=[it.client_id for it in no_gps_items],
                )
            )

    # 与时光轴一致，按时间倒序排列（最新在前）
    clusters.sort(key=lambda c: (c.happened_at, c.has_gps), reverse=True)
    for idx, c in enumerate(clusters, start=1):
        c.cluster_id = f"c-{idx}"
    return clusters


def merge_same_location_clusters(
    clusters: list[PlannedCluster],
    distance_threshold_km: float = 3.0,
) -> list[PlannedCluster]:
    """逆地理编码完成后：同日同名地标且距离不超过 2 倍阈值（至少 6km）的相邻簇自动二次合并。"""
    max_merge_km = max(distance_threshold_km * 2.0, 6.0)
    merged: list[PlannedCluster] = []

    for c in clusters:
        norm_name = c.location_name.strip()
        target: PlannedCluster | None = None
        if norm_name and c.has_gps and c.latitude is not None and c.longitude is not None:
            for existing in merged:
                if (
                    existing.day_key == c.day_key
                    and existing.has_gps
                    and existing.location_name.strip() == norm_name
                    and existing.latitude is not None
                    and existing.longitude is not None
                    and haversine_km(existing.latitude, existing.longitude, c.latitude, c.longitude)
                    <= max_merge_km
                ):
                    target = existing
                    break

        if target is not None:
            target.client_ids.extend(c.client_ids)
            total_geo = max(1, target._geo_count) + max(1, c._geo_count)
            target_lat_sum = target._lat_sum if target._geo_count > 0 else (target.latitude or 0.0)
            target_lng_sum = target._lng_sum if target._geo_count > 0 else (target.longitude or 0.0)
            c_lat_sum = c._lat_sum if c._geo_count > 0 else (c.latitude or 0.0)
            c_lng_sum = c._lng_sum if c._geo_count > 0 else (c.longitude or 0.0)
            target._lat_sum = target_lat_sum + c_lat_sum
            target._lng_sum = target_lng_sum + c_lng_sum
            target._geo_count = total_geo
            target.latitude = round(target._lat_sum / total_geo, 6)
            target.longitude = round(target._lng_sum / total_geo, 6)
            if c.happened_at < target.happened_at:
                target.happened_at = c.happened_at
        else:
            merged.append(c)

    merged.sort(key=lambda c: (c.happened_at, c.has_gps), reverse=True)
    for idx, c in enumerate(merged, start=1):
        c.cluster_id = f"c-{idx}"
    return merged


def match_existing_moments(
    clusters: list[PlannedCluster],
    existing_moments: Iterable[object],
    distance_threshold_km: float = 3.0,
    tz_offset_minutes: int = 0,
) -> None:
    """为每个规划簇查找用户已有的同日邻近时光节点，给出自动合并建议。"""
    moments_by_day: dict[str, list[object]] = {}
    for m in existing_moments:
        happened_at = getattr(m, "happened_at", None)
        if happened_at is None:
            continue
        day = _local_day_from_utc(happened_at, tz_offset_minutes)
        moments_by_day.setdefault(day, []).append(m)

    for c in clusters:
        if c.day_key == "unknown":
            continue
        candidates = moments_by_day.get(c.day_key)
        if not candidates:
            continue

        matched = None
        best_dist = float("inf")
        c_name = c.location_name.strip()

        for m in candidates:
            m_lat = getattr(m, "latitude", None)
            m_lng = getattr(m, "longitude", None)
            m_name = (getattr(m, "location_name", "") or "").strip()

            if c.latitude is not None and c.longitude is not None and m_lat is not None and m_lng is not None:
                d = haversine_km(c.latitude, c.longitude, float(m_lat), float(m_lng))
                if d <= distance_threshold_km and d < best_dist:
                    best_dist = d
                    matched = m
            elif c_name and m_name and c_name == m_name and matched is None:
                matched = m

        if matched is not None:
            c.matched_moment_id = getattr(matched, "id", None)
            c.matched_moment_label = (
                (getattr(matched, "location_name", "") or "").strip()
                or (getattr(matched, "city", "") or "").strip()
                or f"{c.day_key} 已有记录"
            )
