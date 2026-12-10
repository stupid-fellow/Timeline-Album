"""单元测试 — 批量上传照片按时间与地点自动聚类算法。"""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.utils.clustering import (
    ClusterInputItem,
    cluster_media_items,
    haversine_km,
    match_existing_moments,
    merge_same_location_clusters,
)


@pytest.mark.unit
class TestMediaClustering:
    def test_haversine_known_distance(self):
        # 杭州西湖 到 上海人民广场 约 165 km
        dist = haversine_km(30.259, 120.148, 31.2304, 121.4737)
        assert 155.0 < dist < 175.0
        assert haversine_km(29.6321, 94.3717, 29.6321, 94.3717) == pytest.approx(0.0, abs=1e-6)

    def test_same_day_nearby_photos_merge_into_one_cluster(self):
        # 同一天在林芝迎宾大道附近相距约 400 米的两张照片 -> 归为同一节点
        items = [
            ClusterInputItem(
                client_id="p1",
                file_name="a.jpg",
                taken_at=datetime(2026, 12, 9, 9, 0, 0, tzinfo=timezone.utc),
                local_day="2026-12-09",
                latitude=29.6321,
                longitude=94.3717,
            ),
            ClusterInputItem(
                client_id="p2",
                file_name="b.jpg",
                taken_at=datetime(2026, 12, 9, 9, 20, 0, tzinfo=timezone.utc),
                local_day="2026-12-09",
                latitude=29.6350,
                longitude=94.3730,
            ),
        ]
        clusters = cluster_media_items(items, distance_threshold_km=3.0)
        assert len(clusters) == 1
        assert clusters[0].client_ids == ["p1", "p2"]
        assert clusters[0].day_key == "2026-12-09"
        assert clusters[0].happened_at == datetime(2026, 12, 9, 9, 0, 0, tzinfo=timezone.utc)
        assert clusters[0].latitude == pytest.approx((29.6321 + 29.6350) / 2, abs=1e-5)

    def test_same_day_far_apart_and_different_day_same_place_split_into_separate_clusters(self):
        items = [
            # 12/09 林芝
            ClusterInputItem(
                client_id="linzhi_1",
                file_name="lz1.jpg",
                taken_at=datetime(2026, 12, 9, 3, 0, 0, tzinfo=timezone.utc),
                local_day="2026-12-09",
                latitude=29.6321,
                longitude=94.3717,
            ),
            # 12/09 同一天但飞到拉萨（约 320km 远）-> 独立节点
            ClusterInputItem(
                client_id="lhasa_1",
                file_name="ls1.jpg",
                taken_at=datetime(2026, 12, 9, 10, 0, 0, tzinfo=timezone.utc),
                local_day="2026-12-09",
                latitude=29.6525,
                longitude=91.1721,
            ),
            # 12/10 隔天回到林芝同一位置 -> 独立节点
            ClusterInputItem(
                client_id="linzhi_next_day",
                file_name="lz2.jpg",
                taken_at=datetime(2026, 12, 10, 2, 0, 0, tzinfo=timezone.utc),
                local_day="2026-12-10",
                latitude=29.6322,
                longitude=94.3718,
            ),
        ]
        clusters = cluster_media_items(items, distance_threshold_km=3.0)
        assert len(clusters) == 3
        # 结果按时间倒序排列，与时光轴展示顺序一致
        assert [c.client_ids for c in clusters] == [["linzhi_next_day"], ["lhasa_1"], ["linzhi_1"]]

    def test_timezone_offset_keeps_early_morning_local_photos_on_same_day(self):
        # 东八区（tz_offset_minutes = -480）：
        # 北京时间 2026-12-09 01:30 = UTC 2026-12-08 17:30
        # 北京时间 2026-12-09 15:00 = UTC 2026-12-09 07:00
        # 即使没显式传 local_day，按东八区也应归为同一天 2026-12-09
        items = [
            ClusterInputItem(
                client_id="early",
                file_name="e.jpg",
                taken_at=datetime(2026, 12, 8, 17, 30, 0, tzinfo=timezone.utc),
                local_day=None,
                latitude=39.9042,
                longitude=116.4074,
            ),
            ClusterInputItem(
                client_id="afternoon",
                file_name="a.jpg",
                taken_at=datetime(2026, 12, 9, 7, 0, 0, tzinfo=timezone.utc),
                local_day=None,
                latitude=39.9050,
                longitude=116.4080,
            ),
        ]
        clusters = cluster_media_items(items, distance_threshold_km=3.0, tz_offset_minutes=-480)
        assert len(clusters) == 1
        assert clusters[0].day_key == "2026-12-09"
        assert clusters[0].client_ids == ["early", "afternoon"]

    def test_no_gps_photos_group_separately_by_day(self):
        items = [
            ClusterInputItem("g1", "g1.jpg", datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc), "2026-11-28", 43.7711, 11.2486),
            ClusterInputItem("nogps1", "w1.jpg", datetime(2026, 11, 28, 11, 0, tzinfo=timezone.utc), "2026-11-28", None, None),
            ClusterInputItem("nogps2", "w2.jpg", datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc), "2026-11-28", None, None),
        ]
        clusters = cluster_media_items(items, distance_threshold_km=3.0)
        assert len(clusters) == 2
        by_gps = {c.has_gps: c for c in clusters}
        assert by_gps[True].client_ids == ["g1"]
        assert by_gps[False].client_ids == ["nogps1", "nogps2"]

    def test_merge_same_location_clusters_and_match_existing_moments(self):
        # 同一天两个子簇距离 4km（略大于 3km），但逆地理编码均解析为「西湖风景区」-> 自动再合并
        items = [
            ClusterInputItem("a", "a.jpg", datetime(2026, 8, 1, 2, 0, tzinfo=timezone.utc), "2026-08-01", 30.2400, 120.1400),
            ClusterInputItem("b", "b.jpg", datetime(2026, 8, 1, 4, 0, tzinfo=timezone.utc), "2026-08-01", 30.2750, 120.1450),
        ]
        clusters = cluster_media_items(items, distance_threshold_km=3.0)
        assert len(clusters) == 2
        for c in clusters:
            c.location_name = "西湖风景区"
            c.city = "杭州市"
        merged = merge_same_location_clusters(clusters, distance_threshold_km=3.0)
        assert len(merged) == 1
        assert set(merged[0].client_ids) == {"a", "b"}

        # 与已有同日同地 Moment 匹配（UTC 时间按东八区落在 2026-08-01）
        existing = [
            SimpleNamespace(
                id=42,
                happened_at=datetime(2026, 8, 1, 1, 0, 0),  # naive UTC -> 北京时间 2026-08-01 09:00
                location_name="西湖风景区",
                latitude=30.258,
                longitude=120.142,
            )
        ]
        match_existing_moments(merged, existing, distance_threshold_km=3.0, tz_offset_minutes=-480)
        assert merged[0].matched_moment_id == 42
        assert merged[0].matched_moment_label == "西湖风景区"
