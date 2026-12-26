from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import JSON, Boolean, Float, Integer, LargeBinary, String, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

DEMO = os.getenv("GROOVE_DEMO") == "1"
ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.getenv("GROOVE_DATA", ROOT / "data")).resolve()
DATA.mkdir(exist_ok=True, parents=True)
DB = DATA / ("demo.sqlite3" if DEMO else "groove.sqlite3")
engine = create_engine(
    "sqlite:///" + DB.as_posix(), connect_args={"check_same_thread": False, "timeout": 10}
)


@event.listens_for(engine, "connect")
def connect(c, _):
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")


Session = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Record(Base):
    __tablename__ = "records"
    id: Mapped[int] = mapped_column(primary_key=True)
    public: Mapped[dict] = mapped_column(JSON)
    private: Mapped[dict] = mapped_column(JSON)


class RecordingMetadata(Base):
    __tablename__ = "recording_metadata"
    artist: Mapped[str] = mapped_column(String, primary_key=True)
    title: Mapped[str] = mapped_column(String, primary_key=True)
    album: Mapped[str] = mapped_column(String, primary_key=True)
    fields: Mapped[dict] = mapped_column(JSON)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    retry_at: Mapped[float] = mapped_column(Float, default=0)


class AlbumMetadata(Base):
    __tablename__ = "album_metadata"
    artist: Mapped[str] = mapped_column(String, primary_key=True)
    album: Mapped[str] = mapped_column(String, primary_key=True)
    fields: Mapped[dict] = mapped_column(JSON)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    retry_at: Mapped[float] = mapped_column(Float, default=0)


class Image(Base):
    __tablename__ = "images"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary)


class Play(Base):
    __tablename__ = "plays"
    id: Mapped[int] = mapped_column(primary_key=True)
    started: Mapped[float] = mapped_column(Float, index=True)
    seconds: Mapped[float] = mapped_column(Float, default=0.0)
    session: Mapped[str] = mapped_column(String, index=True)
    record_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    track: Mapped[dict] = mapped_column(JSON)
    confidence: Mapped[str] = mapped_column(String)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    sent: Mapped[bool] = mapped_column(Boolean, default=False)


class Setting(Base):
    __tablename__ = "settings"
    name: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


def get(db, key, default):
    s = db.get(Setting, key)
    return s.value if s else default


def put(db, key, value):
    db.merge(Setting(name=key, value=value))


def migrate():
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations").replace("%", "%%"))
    command.upgrade(config, "head")


def backup(dest):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".partial")
    with sqlite3.connect(DB) as src, sqlite3.connect(tmp) as out:
        src.backup(out)
        if out.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Backup integrity check failed")
        out.execute("PRAGMA journal_mode=DELETE")
    src.close()
    out.close()
    tmp.replace(dest)


if __name__ == "__main__":
    backup(DATA / "backups" / time.strftime("%Y%m%d-%H%M%S.sqlite3"))
