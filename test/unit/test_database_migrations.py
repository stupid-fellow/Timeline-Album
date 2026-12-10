from sqlalchemy import create_engine, inspect, text
import pytest

import app.core.database as database
from app.core.database import Base
from app.core.migrations import run_startup_migrations
from app.models import location, moment, photo, share, trip, user, webdav  # noqa: F401

BASELINE_REVISION = "0001_baseline"
HEAD_REVISION = "0004_add_photo_content_hash"


def _build_legacy_engine(tmp_path, name, request, with_auth_version=True):
    """构造一个"旧版 create_all 时代"的存量库（无 alembic_version 表）。"""
    engine = create_engine(f"sqlite:///{tmp_path / name}")
    request.addfinalizer(engine.dispose)
    Base.metadata.create_all(bind=engine)
    if not with_auth_version:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE users DROP COLUMN auth_version"))
    return engine


@pytest.mark.unit
def test_migrated_schema_matches_models(tmp_path):
    """回归（评审 I-21）：迁移到 head 后的 schema 必须与模型一致。

    测试库由 create_all 建、生产库由迁移建——给模型加列而忘写迁移时，
    全部测试仍然通过，生产接口 500。这条比对是唯一的守护。
    SQLite 方言对默认值/类型/部分索引的回读噪音以结构性差异为准：
    只认 add_table / remove_table / add_column / remove_column 四类。
    """
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext

    engine = create_engine(f"sqlite:///{tmp_path / 'drift.db'}")
    try:
        run_startup_migrations(engine)

        context = MigrationContext.configure(engine.connect())
        diff = compare_metadata(context, Base.metadata)
        structural = [item for item in diff if item[0] in ("add_table", "remove_table", "add_column", "remove_column")]
        assert structural == [], f"模型与迁移存在结构性漂移: {[str(item)[:120] for item in structural]}"
    finally:
        engine.dispose()


@pytest.mark.unit
def test_schema_drift_guard_detects_a_missing_column(tmp_path):
    """漂移守护的灵敏度验证：模型多出一列时比对必须报差异。

    用「克隆真实 users 表 + 临时加列」的独立 metadata 证明守护「能红」——
    守护测试本身不能是恒真的。
    """
    from sqlalchemy import Column, Integer, MetaData

    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext

    from app.core.database import Base as metadata_base

    engine = create_engine(f"sqlite:///{tmp_path / 'drift-sim.db'}")
    try:
        run_startup_migrations(engine)

        drifted = MetaData()
        cloned_users = metadata_base.metadata.tables["users"].to_metadata(drifted)
        cloned_users.append_column(Column("drift_probe", Integer))

        context = MigrationContext.configure(engine.connect())
        diff = compare_metadata(context, drifted)
        # add_column 的形状是 (op, None, '<table>', Column(...))
        added_columns = [item for item in diff if item[0] == "add_column"]
        assert any(item[2] == "users" and item[3].name == "drift_probe" for item in added_columns), diff
    finally:
        engine.dispose()


@pytest.mark.unit
def test_fresh_database_upgrades_to_full_schema_and_is_idempotent(tmp_path):
    """全新空库：upgrade head 建全表，重复执行幂等。"""
    engine = create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")

    run_startup_migrations(engine)
    run_startup_migrations(engine)

    tables = set(inspect(engine).get_table_names())
    assert {"users", "trips", "locations", "photos", "shares", "moments", "webdav_configs", "alembic_version"} <= tables
    version = engine.connect().execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == HEAD_REVISION


@pytest.mark.unit
def test_legacy_db_with_auth_version_is_stamped_without_data_loss(tmp_path, request):
    """存量库已含 auth_version：直接登记基线，数据原样保留。"""
    engine = _build_legacy_engine(tmp_path, "legacy-current.db", request)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (username, password_hash, auth_version, created_at) "
                "VALUES ('keeper', 'hash', 1, '2026-01-01')"
            )
        )

    run_startup_migrations(engine)

    version = engine.connect().execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == HEAD_REVISION
    kept = engine.connect().execute(
        text("SELECT username FROM users WHERE username = 'keeper'")
    ).scalar_one()
    assert kept == "keeper"


@pytest.mark.unit
def test_oldest_legacy_db_gets_auth_version_then_stamped(tmp_path, request):
    """最老的存量库缺 auth_version 列：先补列再登记基线并升级到 head。"""
    engine = _build_legacy_engine(tmp_path, "legacy-old.db", request, with_auth_version=False)

    columns = {column["name"] for column in inspect(engine).get_columns("users")}
    assert "auth_version" not in columns

    run_startup_migrations(engine)

    columns = {column["name"] for column in inspect(engine).get_columns("users")}
    assert "auth_version" in columns
    version = engine.connect().execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == HEAD_REVISION


@pytest.mark.unit
def test_sqlite_pragmas_enforce_integrity_and_busy_timeout(tmp_path, request):
    """_apply_sqlite_pragmas 应开启外键约束并设置 busy_timeout。"""
    import sqlite3

    connection = sqlite3.connect(f"{tmp_path / 'pragma.db'}")
    request.addfinalizer(connection.close)

    database._apply_sqlite_pragmas(connection)

    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


@pytest.mark.unit
def test_sqlite_pragmas_reject_orphan_rows(tmp_path, request):
    """启用 foreign_keys 后，孤儿行（引用不存在地点的照片）必须被数据库拒绝。"""
    import sqlite3

    connection = sqlite3.connect(f"{tmp_path / 'fk.db'}")
    request.addfinalizer(connection.close)
    connection.execute(
        "CREATE TABLE locations (id INTEGER PRIMARY KEY)"
    )
    connection.execute(
        "CREATE TABLE photos ("
        "id INTEGER PRIMARY KEY, "
        "location_id INTEGER NOT NULL REFERENCES locations(id) ON DELETE CASCADE"
        ")"
    )

    database._apply_sqlite_pragmas(connection)

    connection.execute("INSERT INTO locations (id) VALUES (1)")
    connection.commit()
    try:
        connection.execute("INSERT INTO photos (id, location_id) VALUES (1, 999)")
        raised = False
    except sqlite3.IntegrityError:
        raised = True
    assert raised, "外键约束未生效：孤儿照片行被静默写入"


@pytest.mark.unit
def test_pragma_listener_survives_sqlalchemy_connect_dispatch(tmp_path, request):
    """回归测试：监听器必须兼容 SQLAlchemy connect 事件的
    双参数签名（dbapi_connection, connection_record）——
    此前因签名不匹配导致应用启动即崩溃且测试未能覆盖该路径。"""
    engine = create_engine(f"sqlite:///{tmp_path / 'listener.db'}")
    request.addfinalizer(engine.dispose)

    database.register_sqlite_pragma_listener(engine)

    # 真实走一次引擎连接，触发事件派发；签名不匹配会在此抛 TypeError
    with engine.connect() as connection:
        foreign_keys = connection.exec_driver_sql("PRAGMA foreign_keys").scalar()
        busy_timeout = connection.exec_driver_sql("PRAGMA busy_timeout").scalar()
    assert foreign_keys == 1
    assert busy_timeout == 5000


@pytest.mark.unit
def test_upgrade_creates_moments_and_extends_photos(tmp_path, request):
    """0002 迁移应创建 moments 表并扩展 photos 支持 moment_id 与视频元数据。"""
    from datetime import datetime, timezone
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import sessionmaker
    from app.models.moment import Moment
    from app.models.photo import Photo
    from app.models.user import User

    engine = create_engine(f"sqlite:///{tmp_path / 'moments_schema.db'}")
    request.addfinalizer(engine.dispose)

    run_startup_migrations(engine)

    insp = inspect(engine)
    assert "moments" in set(insp.get_table_names())
    photo_cols = {c["name"] for c in insp.get_columns("photos")}
    assert {
        "moment_id",
        "media_type",
        "mime_type",
        "duration",
        "taken_at",
        "latitude",
        "longitude",
        "sort_order",
    } <= photo_cols

    Session = sessionmaker(bind=engine)
    with Session() as db:
        u = User(username="m_owner", password_hash="hash")
        db.add(u)
        db.flush()
        m = Moment(
            user_id=u.id,
            happened_at=datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc),
            location_name="杭州 · 西湖",
            latitude=30.259,
            longitude=120.148,
            note="晴天",
        )
        db.add(m)
        db.flush()
        p = Photo(
            location_id=None,
            moment_id=m.id,
            original_path="videos/clip.mp4",
            thumbnail_path="",
            file_name="clip.mp4",
            file_size=1024,
            media_type="video",
            mime_type="video/mp4",
            duration=12.5,
        )
        db.add(p)
        db.commit()
        assert p.id is not None

        # 约束校验：location_id 与 moment_id 不可同时为空
        orphan = Photo(
            location_id=None,
            moment_id=None,
            original_path="a.jpg",
            thumbnail_path="a_thumb.jpg",
            file_name="a.jpg",
            file_size=10,
        )
        db.add(orphan)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


@pytest.mark.unit
def test_legacy_db_without_alembic_version_runs_0002(tmp_path, request):
    """真实的 0001 老库（无 moments 表、无 photos.moment_id、无 alembic_version）应自动升级到 0002。"""
    engine = create_engine(f"sqlite:///{tmp_path / 'true_legacy_0001.db'}")
    request.addfinalizer(engine.dispose)

    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username VARCHAR(50) NOT NULL UNIQUE, "
            "password_hash VARCHAR(255) NOT NULL, auth_version INTEGER NOT NULL DEFAULT 1, created_at DATETIME)"
        ))
        conn.execute(text(
            "CREATE TABLE trips (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, "
            "title VARCHAR(200) NOT NULL, description TEXT, start_date DATE NOT NULL, end_date DATE NOT NULL, "
            "created_at DATETIME, updated_at DATETIME)"
        ))
        conn.execute(text(
            "CREATE TABLE locations (id INTEGER PRIMARY KEY AUTOINCREMENT, trip_id INTEGER NOT NULL, "
            "name VARCHAR(200) NOT NULL, address VARCHAR(500) NOT NULL, longitude FLOAT NOT NULL, "
            "latitude FLOAT NOT NULL, city VARCHAR(50) NOT NULL, province VARCHAR(50) NOT NULL, "
            "note TEXT, sort_order INTEGER DEFAULT 0, created_at DATETIME)"
        ))
        conn.execute(text(
            "CREATE TABLE photos (id INTEGER PRIMARY KEY AUTOINCREMENT, location_id INTEGER NOT NULL, "
            "original_path VARCHAR(500) NOT NULL, thumbnail_path VARCHAR(500) NOT NULL, "
            "file_name VARCHAR(255) NOT NULL, file_size BIGINT NOT NULL, created_at DATETIME)"
        ))
        conn.execute(text(
            "CREATE TABLE shares (id INTEGER PRIMARY KEY AUTOINCREMENT, trip_id INTEGER NOT NULL, "
            "token VARCHAR(64) NOT NULL UNIQUE, expires_at DATETIME NOT NULL, created_at DATETIME)"
        ))
        conn.execute(text("INSERT INTO users (id, username, password_hash) VALUES (1, 'olduser', 'hash')"))
        conn.execute(text(
            "INSERT INTO trips (id, user_id, title, start_date, end_date) "
            "VALUES (1, 1, 'oldtrip', '2025-01-01', '2025-01-02')"
        ))
        conn.execute(text(
            "INSERT INTO locations (id, trip_id, name, address, longitude, latitude, city, province) "
            "VALUES (1, 1, 'loc', 'addr', 120.0, 30.0, '杭州', '浙江')"
        ))
        conn.execute(text(
            "INSERT INTO photos (id, location_id, original_path, thumbnail_path, file_name, file_size) "
            "VALUES (1, 1, 'a.jpg', 'a_thumb.jpg', 'a.jpg', 100)"
        ))

    run_startup_migrations(engine)

    insp = inspect(engine)
    assert "moments" in set(insp.get_table_names())
    photo_cols = {c["name"] for c in insp.get_columns("photos")}
    assert {"moment_id", "media_type", "mime_type", "duration", "taken_at", "latitude", "longitude", "sort_order"} <= photo_cols
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == HEAD_REVISION
        assert conn.execute(text("SELECT media_type FROM photos WHERE id = 1")).scalar_one() == "image"
