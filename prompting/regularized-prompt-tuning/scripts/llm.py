"""Calls to Claude, with a spend limit."""
import json
import os
import subprocess
import tempfile
import threading


class SpendLimit(RuntimeError):
    pass


class LLM:
    """Calls Claude and stops at a spend limit.

    Each role has a route. "api" uses the SDK's standard credentials and sends only our text.
    "claude_cli" uses the signed-in `claude` command, which is covered by a Claude plan but adds
    some text of its own to each request, so keep the classifier on "api".
    """

    def __init__(self, config, client=None, spent=0.0):
        self.config = config
        self.spent = spent
        self.lock = threading.Lock()
        for m in config["models"].values():
            if m["route"] == "api" and m["id"] not in config["usd_per_million_tokens"]:
                raise SystemExit(f"Add the price of {m['id']} to usd_per_million_tokens, so the spend limit can work.")
        if client is None and any(m["route"] == "api" for m in config["models"].values()):
            import anthropic
            client = anthropic.Anthropic(max_retries=8)
        self.client = client

    def call(self, role, system, user, schema=None, before=None):
        """`before` is the start of the user message, when it repeats between calls. The API caches
        it together with the system prompt, unless they are shorter than the model's minimum."""
        model = self.config["models"][role]
        if model["route"] == "claude_cli":
            return self._cli(model, system, (before or "") + user, schema)
        if self.spent >= self.config["max_spend_usd"]:
            raise SpendLimit(f"Spent ${self.spent:.2f}, the limit is ${self.config['max_spend_usd']:.2f}")
        output = {"effort": model["effort"]}
        if schema:
            output["format"] = {"type": "json_schema", "schema": schema}
        content, mark = user, {"cache_control": {"type": "ephemeral"}}
        if before and before.strip():
            content = [{"type": "text", "text": before, **mark}, {"type": "text", "text": user}]
        elif before is not None:
            system = [{"type": "text", "text": system, **mark}]
        message = self.client.messages.create(
            model=model["id"], max_tokens=model["max_tokens"], system=system,
            messages=[{"role": "user", "content": content}],
            thinking={"type": "adaptive", "display": "summarized"}, output_config=output,
            timeout=max(120, model["max_tokens"] / 25))
        price = self.config["usd_per_million_tokens"][model["id"]]
        usage, tokens_out = message.usage, message.usage.output_tokens
        written, cached = usage.cache_creation_input_tokens or 0, usage.cache_read_input_tokens or 0
        # The usual cache prices. Some models read for less, so this never counts too little.
        cost = ((usage.input_tokens + 1.25 * written + 0.1 * cached) * price["input"] + tokens_out * price["output"]) / 1e6
        with self.lock:
            self.spent += cost
        text = "".join(b.text for b in message.content if b.type == "text")
        data = None
        if message.stop_reason == "end_turn":
            try:
                data = json.loads(text) if schema else text.strip()
            except json.JSONDecodeError:
                pass
        return {
            "data": data,
            "thinking": "\n".join(b.thinking for b in message.content if b.type == "thinking" and b.thinking),
            "stop_reason": message.stop_reason,
            "tokens_in": usage.input_tokens + written + cached, "tokens_written": written, "tokens_cached": cached,
            "tokens_out": tokens_out, "usd": cost,
        }

    def _cli(self, model, system, user, schema):
        """Runs from an empty folder and without API credentials, so the plan is used, not the API."""
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        command = ["claude", "-p", "--model", model["id"], "--effort", model["effort"], "--system-prompt", system,
                   "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands",
                   "--no-session-persistence", "--output-format", "json"]
        if schema:
            command += ["--json-schema", json.dumps(schema)]
        problem = ""
        for _ in range(3):
            with tempfile.TemporaryDirectory() as empty:
                run = subprocess.run(command, input=user, capture_output=True, text=True, env=env, cwd=empty, timeout=900)
            try:
                reply = json.loads(run.stdout)
            except json.JSONDecodeError:
                reply = {"is_error": True, "result": run.stderr[-500:]}
            data = reply.get("structured_output") if schema else reply.get("result")
            if not reply.get("is_error") and (not schema or set(schema["required"]) <= set(data or {})):
                usage = reply["usage"]
                written, cached = (usage.get(f"cache_{k}_input_tokens", 0) for k in ("creation", "read"))
                return {"data": data, "thinking": "", "stop_reason": "end_turn",
                        "tokens_in": usage["input_tokens"] + written + cached, "tokens_written": written, "tokens_cached": cached,
                        "tokens_out": usage["output_tokens"], "usd": 0.0, "plan_usd": reply.get("total_cost_usd", 0.0)}
            problem = str(reply.get("result"))
        raise RuntimeError(f"The claude command failed 3 times: {problem}")
