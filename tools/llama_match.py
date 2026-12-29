"""Run the existing real-time match relay with an offline, loopback-only llama.cpp server."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import socket
import subprocess
import time
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path

FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
GUIDE = [
    "StarCraft II Terran commander. Which production plan counters the observed enemy? Reply with one letter only. A = anti-air against AIR units, T = tanks versus HEAVY ground or splash units, M = medivac support against swarms, B = balanced army otherwise.",
    "StarCraft II Terran commander. Choose the best combat tactic against the observed enemy. Reply with a single letter. K = kite melee, F = focus fire on single or air targets, L = hold a defensive line against ranged armies.",
]


def situation(text: str) -> str:
    intel = text.split("近75秒见过")[-1].split("。")[0]
    names, _, reports = intel.partition("，")
    enemies = names.replace("、", ", ").replace("未见", "unknown")
    current = re.sub(r"峰值(\d+)距今(\d+)秒", r" count=\1, age=\2s", reports)
    match = re.search(r"枪兵(\d+)掠夺(\d+)坦克(\d+)医疗机(\d+)", text)
    if not match:
        raise ValueError("Expected combined-arms observation")
    mar, ma, tank, med = match.groups()
    return f"Own army: {mar} marines, {ma} marauders, {tank} tanks, {med} medivacs. Enemy units: {enemies}. Threat report: {current}"


GRAMMAR = ["root ::= [TMBA]", "root ::= [KFL]"]


def save(path: Path, content: str) -> None:
    tmp = path.with_suffix(".pending")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


@contextmanager
def server(exe: Path, model: Path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    key = secrets.token_urlsafe(24)
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    cmd = [
        str(exe),
        "-m",
        str(model),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--offline",
        "--no-webui",
        "--api-key",
        key,
        "-t",
        "5",
        "-tb",
        "6",
        "-c",
        "2048",
        "-np",
        "1",
        "-dev",
        "none",
        "-ngl",
        "0",
        "-cram",
        "0",
    ]
    proc = subprocess.Popen(
        cmd,
        cwd=exe.parent,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=FLAGS,
    )
    try:
        deadline = time.monotonic() + 75
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError("Local model failed to load")
            conn = HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                conn.request("GET", "/health", headers=headers)
                res = conn.getresponse()
                res.read()
                if res.status == 200:
                    break
            except OSError:
                pass
            finally:
                conn.close()
            time.sleep(0.15)
        else:
            raise TimeoutError("Local model not ready")

        def classify(text: str, slot: int):
            if proc.poll() is not None or not text.startswith("SC2人族合成部队。"):
                raise ValueError("No active model or bad battle prompt")
            messages = [dict(role="system", content=GUIDE[slot]), dict(role="user", content=situation(text))]
            payload = dict(
                messages=messages, temperature=0, seed=1234, max_tokens=3, grammar=GRAMMAR[slot], stream=False
            )
            client = HTTPConnection("127.0.0.1", port, timeout=32)
            start = time.monotonic()
            try:
                client.request(
                    "POST", "/v1/chat/completions", json.dumps(payload, ensure_ascii=False).encode(), headers
                )
                response = client.getresponse()
                raw = response.read()
                if response.status != 200:
                    raise RuntimeError(f"Local HTTP status {response.status}")
                result = json.loads(raw)
                answer = result["choices"][0]["message"]["content"].strip()
                return dict(
                    output=answer,
                    ms=round((time.monotonic() - start) * 1000, 1),
                    usage=result["usage"],
                    finish=result["choices"][0]["finish_reason"],
                    empty=False,
                )
            finally:
                client.close()

        def ask(text: str):
            parts = [classify(text, slot) for slot in (0, 1)]
            output = " ".join(p["output"] for p in parts)
            if not re.fullmatch("[TMBA] [KFL]", output):
                raise ValueError("Invalid model response")
            return dict(
                output=output, input=situation(text), parts=parts, ms=round(sum(p["ms"] for p in parts), 1), empty=False
            )

        yield ask
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=20)


class LocalClassifier:
    def __init__(self, dest: Path, exe: Path, model: Path, ask):
        self.dest = dest
        self.ask = ask
        self.model = model.stem
        self.meta = dict(
            model=self.model,
            weights_sha256=digest(model),
            server_sha256=digest(exe),
            temperature=0,
            seed=1234,
            system=GUIDE,
            grammar=GRAMMAR,
            attempts=[],
        )

    def complete(self, prompt: str) -> str:
        n = len(self.meta["attempts"]) + 1
        save(self.dest / f"request-{n}.txt", prompt)
        reply = self.ask(prompt)
        self.meta["attempts"].append(dict(name=self.dest.name, n=n, **reply))
        save(self.dest / f"answer-{n}.txt", reply["output"])
        save(self.dest / "model.json", json.dumps(self.meta, ensure_ascii=False, indent=2))
        return str(reply["output"])

    def receipts(self) -> None:
        rows = (self.dest / "match.jsonl").read_text(encoding="utf-8").splitlines()
        recorded = {e["n"]: e["content"] for line in rows if (e := json.loads(line))["kind"] == "response"}
        for row in self.meta["attempts"]:
            row["recorded_in_game"] = recorded.get(row["n"]) == row["output"]
        save(self.dest / "model.json", json.dumps(self.meta, ensure_ascii=False, indent=2))
        print("RECEIPTS", len(recorded), len(self.meta["attempts"]), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--server", type=Path, required=True)
    args = parser.parse_args()
    with server(args.server.resolve(strict=True), args.model.resolve(strict=True)) as ask:
        for text in ["stalker、immortal，HEAVY峰值8距今4秒", "mutalisk，AIR峰值6距今2秒"]:
            print(ask("SC2人族合成部队。近75秒见过" + text + "。我方枪兵16掠夺2坦克1医疗机1，选未来205秒路线与战术。"))


if __name__ == "__main__":
    main()
