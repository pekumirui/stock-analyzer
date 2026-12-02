import argparse
import json
import os
import secrets
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE_TOOLS = ["Agent", "NotebookEdit", "Skill", "TodoWrite"]
JQUANTS_DOC_MCP = {"type": "stdio", "command": str(Path.home() / ".local/bin/j-quants-doc-mcp"),
                   "env": {"JQUANTS_BASE_URL": f"file://{Path.home() / 'jquants-spec'}"}}
JQUANTS_HINT = "\n\nJ-Quants API（V2）のキーは環境変数 JQUANTS_API_KEY に入っている。"
ANSWER_FORMAT = ("\n\n最後に、次のキーを持つ JSON を ```json のコードブロックで 1 つだけ出して。"
                 "金額は百万円の数値、% は小数 1 桁の数値、分からない値は null: {keys}")


def conditions(kabu_url: str, kabu_token: str) -> dict[str, dict]:
    kabu = {"type": "http", "url": kabu_url, "headers": {"Authorization": f"Bearer {kabu_token}"}}
    return {
        "web": {"mcp": {}, "allow": ["WebSearch", "WebFetch"], "deny": ["Bash"], "jquants": False},
        "jquants": {"mcp": {"jquants-doc": JQUANTS_DOC_MCP}, "allow": ["Bash", "mcp__jquants-doc"],
                    "deny": ["WebSearch", "WebFetch"], "jquants": True},
        "kabu": {"mcp": {"kabu": kabu}, "allow": ["mcp__kabu"], "deny": ["Bash", "WebSearch", "WebFetch"],
                 "jquants": False},
    }


def one(cond_name: str, cond: dict, qid: str, prompt: str, keys: list[str], rep: int, out: Path,
        home: Path, model: str, timeout: int) -> dict:
    dest = out / cond_name / f"{qid}-{rep}"
    dest.mkdir(parents=True, exist_ok=True)
    if (dest / "result.json").exists():
        return json.loads((dest / "result.json").read_text())
    ws = Path("/tmp/notes") / secrets.token_hex(4)
    ws.mkdir(parents=True)
    cfg = ws.parent / f".{ws.name}.mcp.json"
    cfg.write_text(json.dumps({"mcpServers": cond["mcp"]}))
    text = prompt + (JQUANTS_HINT if cond["jquants"] else "") + ANSWER_FORMAT.format(keys=", ".join(keys))
    env = {k: v for k, v in os.environ.items() if k != "JQUANTS_API_KEY" or cond["jquants"]}
    env |= {"CLAUDE_CONFIG_DIR": str(home), "ENABLE_CLAUDEAI_MCP_SERVERS": "false"}
    cmd = ["claude", "-p", text, "--model", model, "--output-format", "stream-json", "--verbose",
           "--strict-mcp-config", "--mcp-config", str(cfg), "--max-turns", "40",
           "--allowedTools", ",".join(cond["allow"]), "--disallowedTools", ",".join(BASE_TOOLS + cond["deny"])]
    try:
        proc = subprocess.run(cmd, cwd=ws, env=env, capture_output=True, text=True, timeout=timeout, check=False)
        stream, err = proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as e:
        stream, err = (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or ""), "timeout"
    finally:
        shutil.rmtree(ws, ignore_errors=True)
        cfg.unlink(missing_ok=True)
    (dest / "stream.jsonl").write_text(stream)
    events = [json.loads(line) for line in stream.splitlines() if line.startswith("{")]
    final = next((e for e in reversed(events) if e.get("type") == "result"), {})
    tools: dict[str, int] = {}
    tool_chars = 0
    for e in events:
        for block in (e.get("message") or {}).get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                tools[block["name"]] = tools.get(block["name"], 0) + 1
            if block.get("type") == "tool_result":
                content = block.get("content")
                tool_chars += len(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False))
    if not final or final.get("is_error"):
        return {"cond": cond_name, "qid": qid, "rep": rep, "cost_usd": None,
                "error": (final.get("result") or err or "no result")[-500:]}
    usage = final.get("usage") or {}
    row = {
        "cond": cond_name, "qid": qid, "rep": rep, "answer": final.get("result", ""),
        "error": None,
        "cost_usd": final.get("total_cost_usd"), "turns": final.get("num_turns"),
        "input_tokens": sum(usage.get(k, 0) for k in ("input_tokens", "cache_creation_input_tokens",
                                                        "cache_read_input_tokens")),
        "output_tokens": usage.get("output_tokens", 0), "tool_calls": tools, "tool_result_chars": tool_chars,
        "duration_ms": final.get("duration_ms"),
    }
    (dest / "result.json").write_text(json.dumps(row, ensure_ascii=False, indent=1))
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--conds", default="web,jquants,kabu")
    ap.add_argument("--questions", default="")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--out", default="/tmp/kab683/runs")
    ap.add_argument("--home", default="/tmp/kab683/home")
    ap.add_argument("--kabu-url", default="http://127.0.0.1:8110/mcp")
    ap.add_argument("--kabu-token", default=os.environ.get("KABU_MCP_TOKEN", "localtok"))
    a = ap.parse_args()
    questions = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
    truth = json.loads((HERE / "truth.json").read_text(encoding="utf-8"))
    picked = [q for q in questions if not a.questions or q in a.questions.split(",")]
    conds = conditions(a.kabu_url, a.kabu_token)
    out = Path(a.out) / a.label
    jobs = [(c, conds[c], q, questions[q], list(truth[q]), r, out, Path(a.home), a.model, a.timeout)
            for r in range(1, a.reps + 1) for q in picked for c in a.conds.split(",")]
    with ThreadPoolExecutor(a.jobs) as pool:
        for row in pool.map(lambda j: one(*j), jobs):
            print(row["cond"], row["qid"], row["rep"], row["cost_usd"], row["error"] or "", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
