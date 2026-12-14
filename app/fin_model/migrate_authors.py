"""KAB-832 で指定された旧7版だけを、銘柄ごとの独立した AI 系列へ移す。"""

import hashlib
import json

from sqlalchemy.engine import Engine

from .authors import ModelAuthor

# id 順の (id, code, model_key, revision, author_ai, doc_hash, saved_at) の照合値。
SOURCE_DIGEST = "605729f454a0d5e2a526f32fb10e957b28cd519c3295da536e522ed789d60627"
REASSIGN = {
    1: ModelAuthor("Claude", "Fable", "5.2"),
    3: ModelAuthor("Claude", "Sonnet", "5.5"),
    4: ModelAuthor("Gemini", "Neon", None),
    5: ModelAuthor("GPT", "Astra", "6.2"),
    6: ModelAuthor("Claude", "Fable", "5.2"),
    7: ModelAuthor("Gemini", "Neon", None),
}


def migrate_model_authors(engine: Engine) -> bool:
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        rows = conn.exec_driver_sql(
            "SELECT id, code, model_key, revision, author_ai, doc_hash, saved_at "
            "FROM fin_models WHERE id BETWEEN 1 AND 7 "
            "AND ai_vendor IS NULL AND ai_model IS NULL AND ai_version IS NULL ORDER BY id"
        )
        source = [tuple(row) for row in rows]
        if hashlib.sha256(json.dumps(source).encode()).hexdigest() != SOURCE_DIGEST:
            return False
        for row_id, author in REASSIGN.items():
            conn.exec_driver_sql(
                "UPDATE fin_models SET ai_vendor=?, ai_model=?, ai_version=?, "
                "model_key=?, author_ai=?, revision=1 WHERE id=?",
                (*author, author.label, author.label, row_id),
            )
        conn.exec_driver_sql("DELETE FROM fin_models WHERE id=2")
        return True
