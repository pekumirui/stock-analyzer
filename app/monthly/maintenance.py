from sqlalchemy import inspect

from ..db import SessionLocal, engine
from ..models import MonthlyElement
from .ingest import apply_issuer_aliases, canonicalize_element_label, plan_yoy_duplicate_merges
from .store import merge_monthly_element_into, rename_monthly_element


def apply_issuer_element_aliases(verbose: bool = True, *, dry_run: bool = False) -> list[dict]:
    insp = inspect(engine)
    if "monthly_elements" not in insp.get_table_names():
        return []
    db = SessionLocal()
    reports: list[dict] = []
    try:
        rows = [
            r for r in db.query(MonthlyElement).all()
            if canonicalize_element_label(
                apply_issuer_aliases(
                    r.code, canonicalize_element_label(r.element, r.unit, r.code),
                    year=r.year,
                ),
                r.unit,
                r.code,
            ) != r.element
        ]
        rows.sort(key=lambda r: (r.code, r.year, r.sort_order, r.element))
        for row in rows:
            old = row.element
            new = canonicalize_element_label(
                apply_issuer_aliases(
                    row.code, canonicalize_element_label(old, row.unit, row.code),
                    year=row.year,
                ),
                row.unit,
                row.code,
            )
            if db.get(MonthlyElement, (row.code, row.year, old)) is None:
                continue
            dst_existed = db.get(MonthlyElement, (row.code, row.year, new)) is not None
            rename_monthly_element(db, row.code, row.year, old, new)
            report = {
                "code": row.code,
                "year": row.year,
                "canonical": new,
                "renamed": [] if dst_existed else [old],
                "deleted": [old] if dst_existed else [],
            }
            reports.append(report)
            if verbose:
                print(f"月次エイリアス: {row.code} {row.year} {old!r} → {new!r}")
        if reports and not dry_run:
            db.commit()
        else:
            db.rollback()
        return reports
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def merge_yoy_duplicate_elements(verbose: bool = True, *, dry_run: bool = False) -> list[dict]:
    insp = inspect(engine)
    if "monthly_elements" not in insp.get_table_names():
        return []
    db = SessionLocal()
    reports: list[dict] = []
    try:
        rows = [
            (r.code, r.year, r.element, r.unit)
            for r in db.query(MonthlyElement).all()
        ]
        plans = plan_yoy_duplicate_merges(rows)
        for code, year, canonical, shorts in plans:
            dst = db.get(MonthlyElement, (code, year, canonical))
            renamed: list[str] = []
            conflicts: list[dict] = []
            deleted: list[str] = []
            if dst is None:
                first = None
                for name in shorts:
                    first = db.get(MonthlyElement, (code, year, name))
                    if first is not None:
                        break
                if first is None:
                    continue
                old = first.element
                rename_monthly_element(db, code, year, old, canonical)
                dst = db.get(MonthlyElement, (code, year, canonical))
                renamed.append(old)
                shorts = [name for name in shorts if name != old]
            if dst is None:
                continue
            for name in shorts:
                src = db.get(MonthlyElement, (code, year, name))
                if src is None:
                    continue
                conflicts.extend(merge_monthly_element_into(db, src, dst))
                deleted.append(name)
                dst = db.get(MonthlyElement, (code, year, canonical))
                if dst is None:
                    break
            if not renamed and not deleted and not conflicts:
                continue
            report = {
                "code": code,
                "year": year,
                "canonical": canonical,
                "renamed": renamed,
                "deleted": deleted,
                "conflicts": conflicts,
            }
            reports.append(report)
            if verbose:
                moved = renamed + deleted
                print(
                    f"月次行を正規化: {code} {year} {moved!r} → {canonical!r}"
                )
                for item in conflicts:
                    print(
                        f"  月{item['month']} 値の衝突: "
                        f"正規名={item['kept']} 短い名={item['dropped']} "
                        f"({item['dropped_from']!r}、正規名を残す)"
                    )
        if reports and not dry_run:
            db.commit()
        else:
            db.rollback()
        return reports
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def monthly_name_drift() -> list[tuple[str, int, str, str]]:
    insp = inspect(engine)
    if "monthly_elements" not in insp.get_table_names():
        return []
    db = SessionLocal()
    try:
        rows = db.query(
            MonthlyElement.code, MonthlyElement.year, MonthlyElement.element, MonthlyElement.unit,
        ).all()
    finally:
        db.close()
    out: list[tuple[str, int, str, str]] = []
    for code, year, element, unit in rows:
        want = canonicalize_element_label(
            apply_issuer_aliases(
                code, canonicalize_element_label(element, unit, code), year=year,
            ),
            unit,
            code,
        )
        if want and want != element:
            out.append((code, year, element, want))
    out.sort()
    return out


def report_monthly_name_drift(verbose: bool = True) -> int:
    drift = monthly_name_drift()
    if drift and verbose:
        codes = sorted({code for code, *_ in drift})
        head = ", ".join(codes[:10]) + (" …" if len(codes) > 10 else "")
        print(
            f"月次の保存名ドリフト: {len(drift)} 行 / {len(codes)} 銘柄 ({head})。"
            "jobs/monthly/monthly_names.py plan で確認、apply で付け替え"
        )
    return len(drift)
