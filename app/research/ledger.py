from __future__ import annotations

import hashlib
import json
import secrets
import zlib
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
from sqlalchemy import (Boolean, CheckConstraint, Column, Date, Float, ForeignKey, Integer, LargeBinary, String, Text,
                        UniqueConstraint, create_engine, event, func, insert, select)
from sqlalchemy.engine import Connection
from sqlalchemy.orm import declarative_base

from app.db import apply_sqlite_pragmas, sqlite_engine_kwargs
from app.literature.db import now_jst
from app.models import JstDateTime
from app.share_paths import share_path

Base = declarative_base()


class SeedRow(Base):
    __tablename__ = "research_seed"
    __table_args__ = (CheckConstraint("id = 1", name="one_row"),)
    id = Column(Integer, primary_key=True)
    seed = Column(String(64), nullable=False, comment="先読みの検査で切る日を決める乱数の種。案の関数には渡さない")
    created_at = Column(JstDateTime, nullable=False)


class PanelRow(Base):
    __tablename__ = "research_panels"
    digest = Column(String(64), primary_key=True, comment="app/research/panel.py の Panel.digest")
    codes = Column(Text, nullable=False, comment="列の銘柄コードの JSON 配列")
    first_used_at = Column(JstDateTime, nullable=False)


class AttemptRow(Base):
    __tablename__ = "research_attempts"
    attempt_id = Column(Integer, primary_key=True, autoincrement=True)
    submitted_at = Column(JstDateTime, nullable=False)
    name = Column(Text, nullable=False)
    family = Column(Text, nullable=False, comment="系統")
    reason = Column(Text, nullable=False)
    source = Column(Text, nullable=False, comment="出典")
    direction = Column(Integer, nullable=False, comment="点数が高いほど上がるなら 1、下がるなら -1")
    parent = Column(Text, comment="親の案の名前")
    panel_digest = Column(String(64), ForeignKey("research_panels.digest"), nullable=False)
    spec_name = Column(Text, nullable=False, comment="app/research/spec.py の SPECS の名前")
    spec_version = Column(Integer, nullable=False)
    spec_fingerprint = Column(String(64), nullable=False)
    referee = Column(String(64), nullable=False, comment="採点に使ったコードの SHA-256")


class TrialRow(Base):
    __tablename__ = "research_trials"
    trial_id = Column(Integer, primary_key=True, autoincrement=True)
    attempt_id = Column(Integer, ForeignKey("research_attempts.attempt_id"), nullable=False, unique=True)
    days = Column(Text, nullable=False, comment="snapshot の行の日の JSON 配列")
    snapshot = Column(LargeBinary, nullable=False, comment="中立化した順位（日 × 銘柄の uint8 を zlib で縮めたもの。255 は値なし）")
    counted_at = Column(JstDateTime, nullable=False)


class ResultRow(Base):
    __tablename__ = "research_results"
    attempt_id = Column(Integer, ForeignKey("research_attempts.attempt_id"), primary_key=True)
    trial_id = Column(Integer, ForeignKey("research_trials.trial_id"), comment="成績を計算しなかった案は NULL")
    passed = Column(Boolean, nullable=False)
    failures = Column(Text, nullable=False, comment="落ちた門と理由の JSON 配列")
    report = Column(Text, nullable=False, comment="design の成績の JSON")
    finished_at = Column(JstDateTime, nullable=False)


class OpeningRow(Base):
    __tablename__ = "research_openings"
    opening_id = Column(Integer, primary_key=True, autoincrement=True)
    stage = Column(String(16), nullable=False)
    bundle = Column(Text, nullable=False, comment="束の名前")
    first = Column(Date, nullable=False)
    last = Column(Date, nullable=False)
    line = Column(Float, nullable=False, comment="合格線（t）")
    panel_digest = Column(String(64), ForeignKey("research_panels.digest"), nullable=False)
    spec_name = Column(Text, nullable=False, comment="app/research/spec.py の SPECS の名前")
    spec_version = Column(Integer, nullable=False)
    spec_fingerprint = Column(String(64), nullable=False)
    opened_at = Column(JstDateTime, nullable=False)


class MemberRow(Base):
    __tablename__ = "research_opening_members"
    __table_args__ = (UniqueConstraint("stage", "trial_id", name="one_opening_per_stage"),)
    opening_id = Column(Integer, ForeignKey("research_openings.opening_id"), primary_key=True)
    trial_id = Column(Integer, ForeignKey("research_trials.trial_id"), primary_key=True)
    stage = Column(String(16), nullable=False)


class VerdictRow(Base):
    __tablename__ = "research_verdicts"
    opening_id = Column(Integer, ForeignKey("research_openings.opening_id"), primary_key=True)
    passed = Column(Boolean, nullable=False, comment="合否だけ。t や IC は残さない")
    decided_at = Column(JstDateTime, nullable=False)


APPEND_ONLY = tuple(
    f"CREATE TRIGGER IF NOT EXISTS {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
    f"BEGIN SELECT RAISE(ABORT, '{table} は足すだけ'); END"
    for table in Base.metadata.tables for verb in ("UPDATE", "DELETE")
)
MISSING = 255


class Refused(Exception):
    pass


@dataclass(frozen=True)
class Basis:
    panel_digest: str
    codes: tuple[str, ...]
    spec_name: str
    spec_version: int
    spec_fingerprint: str


@dataclass(frozen=True)
class Snapshot:
    days: tuple[str, ...]
    ranks: np.ndarray


class PastTrial(NamedTuple):
    trial_id: int
    direction: int
    basis: Basis
    snapshot: Snapshot


class Opening(NamedTuple):
    opening_id: int
    passed: bool | None


def _pack(ranks: np.ndarray) -> bytes:
    return zlib.compress(ranks.tobytes(), 6)


def _unpack(blob: bytes, codes: int) -> np.ndarray:
    return np.frombuffer(zlib.decompress(blob), dtype=np.uint8).reshape(-1, codes)


class Ledger:
    def __init__(self, path: Path | None = None) -> None:
        path = Path(path) if path is not None else share_path("research") / "ledger.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{path}"
        self.engine = create_engine(url, future=True, **sqlite_engine_kwargs(url))
        event.listen(self.engine, "connect", apply_sqlite_pragmas)
        with self._writing() as conn:
            Base.metadata.create_all(conn)
            for ddl in APPEND_ONLY:
                conn.exec_driver_sql(ddl)
            if conn.scalar(select(SeedRow.seed)) is None:
                conn.execute(insert(SeedRow).values(id=1, seed=secrets.token_hex(32), created_at=now_jst()))

    @contextmanager
    def _writing(self) -> Iterator[Connection]:
        with self.engine.connect() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            conn.exec_driver_sql("PRAGMA recursive_triggers=ON")
            yield conn
            conn.commit()

    def _rows(self, query) -> Sequence[Any]:
        with self.engine.connect() as conn:
            return conn.execute(query).all()

    def random(self, attempt_id: int) -> np.random.Generator:
        (seed,), = self._rows(select(SeedRow.seed))
        return np.random.default_rng(int.from_bytes(hashlib.sha256(f"{seed}:{attempt_id}".encode()).digest(), "big"))

    @staticmethod
    def _keep_panel(conn: Connection, basis: Basis) -> None:
        if conn.scalar(select(PanelRow.digest).where(PanelRow.digest == basis.panel_digest)) is None:
            conn.execute(insert(PanelRow).values(digest=basis.panel_digest, codes=json.dumps(basis.codes),
                                                 first_used_at=now_jst()))

    def submit(self, basis: Basis, referee: str, proposal: Mapping[str, Any]) -> int:
        with self._writing() as conn:
            self._keep_panel(conn, basis)
            return conn.execute(insert(AttemptRow).values(
                **proposal, submitted_at=now_jst(), panel_digest=basis.panel_digest, spec_name=basis.spec_name,
                spec_version=basis.spec_version, spec_fingerprint=basis.spec_fingerprint, referee=referee)).inserted_primary_key[0]

    def past_trials(self) -> list[PastTrial]:
        rows = self._rows(select(TrialRow.trial_id, AttemptRow.direction, PanelRow.digest, PanelRow.codes, AttemptRow.spec_name,
                                 AttemptRow.spec_version, AttemptRow.spec_fingerprint, TrialRow.days, TrialRow.snapshot)
                          .join(AttemptRow, AttemptRow.attempt_id == TrialRow.attempt_id)
                          .join(PanelRow, PanelRow.digest == AttemptRow.panel_digest).order_by(TrialRow.trial_id))
        out = []
        for trial_id, direction, digest, codes, name, version, fingerprint, days, blob in rows:
            columns = tuple(json.loads(codes))
            out.append(PastTrial(trial_id, direction, Basis(digest, columns, name, version, fingerprint),
                                 Snapshot(tuple(json.loads(days)), _unpack(blob, len(columns)))))
        return out

    def trials(self) -> int:
        return self._rows(select(func.count()).select_from(TrialRow))[0][0]

    def count_trial(self, attempt_id: int, snapshot: Snapshot, compared_with: int) -> int | None:
        with self._writing() as conn:
            if conn.scalar(select(func.count()).select_from(TrialRow)) != compared_with:
                return None
            return conn.execute(insert(TrialRow).values(
                attempt_id=attempt_id, days=json.dumps(snapshot.days), snapshot=_pack(snapshot.ranks),
                counted_at=now_jst())).inserted_primary_key[0]

    def finish(self, attempt_id: int, trial_id: int | None, passed: bool, failures: Sequence[Sequence[str]],
               report: Mapping[str, Any]) -> None:
        with self._writing() as conn:
            conn.execute(insert(ResultRow).values(
                attempt_id=attempt_id, trial_id=trial_id, passed=passed, finished_at=now_jst(),
                failures=json.dumps(failures, ensure_ascii=False), report=json.dumps(report, ensure_ascii=False)))

    def report_of(self, trial_id: int, basis: Basis | None = None) -> dict[str, Any] | None:
        query = (select(ResultRow.report).join(AttemptRow, AttemptRow.attempt_id == ResultRow.attempt_id)
                 .where(ResultRow.trial_id == trial_id).order_by(ResultRow.attempt_id.desc()))
        if basis is not None:
            query = query.where(AttemptRow.panel_digest == basis.panel_digest,
                                AttemptRow.spec_fingerprint == basis.spec_fingerprint)
        found = self._rows(query.limit(1))
        return json.loads(found[0][0]) if found else None

    def opening(self, stage: str, trial_ids: Collection[int]) -> Opening | None:
        bundles: dict[Opening, set[int]] = {}
        for opening_id, passed, trial_id in self._rows(
                select(MemberRow.opening_id, VerdictRow.passed, MemberRow.trial_id)
                .join(VerdictRow, VerdictRow.opening_id == MemberRow.opening_id, isouter=True).where(MemberRow.stage == stage)):
            bundles.setdefault(Opening(opening_id, passed), set()).add(trial_id)
        return next((opening for opening, trials in bundles.items() if trials == set(trial_ids)), None)

    def open(self, basis: Basis, stage: str, bundle: str, period: tuple[date, date], trial_ids: Sequence[int],
             line: Callable[[int], float], within_spec: bool) -> int:
        with self._writing() as conn:
            self._keep_panel(conn, basis)
            used = conn.scalars(select(MemberRow.trial_id).where(MemberRow.stage == stage)).all()
            if again := sorted(set(used) & set(trial_ids)):
                raise Refused(f"{stage} はもう開けた: 試行 {again}")
            counted = select(func.count()).select_from(OpeningRow).where(OpeningRow.stage == stage)
            opened = conn.scalar(counted.where(OpeningRow.spec_name == basis.spec_name) if within_spec else counted)
            opening_id = conn.execute(insert(OpeningRow).values(
                stage=stage, bundle=bundle, first=period[0], last=period[1], line=line(opened + 1),
                panel_digest=basis.panel_digest, spec_name=basis.spec_name, spec_version=basis.spec_version,
                spec_fingerprint=basis.spec_fingerprint, opened_at=now_jst())).inserted_primary_key[0]
            conn.execute(insert(MemberRow), [{"opening_id": opening_id, "trial_id": t, "stage": stage} for t in trial_ids])
            return opening_id

    def decide(self, opening_id: int, passed: bool) -> None:
        with self._writing() as conn:
            conn.execute(insert(VerdictRow).values(opening_id=opening_id, passed=passed, decided_at=now_jst()))
