# The lend API

How a long-running GPU app (the "home program") lends its GPU to Switchboard. It's two calls on one URL, JSON in and
out. A drop-in Python version is in [`examples/lend_api/gpu_lend.py`](examples/lend_api/gpu_lend.py).

Default URL: `http://127.0.0.1:8421/api/gpu-lend` (both parts are settable in `config.toml` under `[home]`).
If your API wants an extra header, set `headers` there too.

## GET: how things stand

```json
{"lent": true, "ready": false, "who": "Switchboard: ComfyUI", "until": 1767000000, "why_not_ready": "finishing a picture"}
```

| field | meaning |
| --- | --- |
| `lent` | a lend is active |
| `ready` | your app has stepped aside and the GPU is free for the borrower |
| `who` | who asked (Switchboard sends `Switchboard: <job name>`) |
| `until` | Unix time when the lend runs out unless renewed |
| `why_not_ready` | short text shown to the user while waiting |

## POST: start, renew or end

Start or renew:

```json
{"on": true, "who": "Switchboard: ComfyUI", "minutes": 10}
```

End:

```json
{"on": false}
```

Answer `200` with the same body as GET. Answer `409` with `{"error": "..."}` to refuse (for example while cooling
down), and Switchboard will try again later.

## Rules your app should follow

1. **A lend always runs out by itself** at `until`. Switchboard renews it every few minutes while a job runs, so if
   Switchboard crashes your app gets the GPU back on its own.
2. When a lend starts, finish or pause what you're doing, free your GPU memory (unload models), then set
   `ready: true`.
3. When the lend ends (or runs out), load your models again and carry on.
4. Cap a single request at whatever is sensible for you (the example caps at 60 minutes) and keep a short cooldown
   between lends if you need guaranteed time on the GPU.
5. Answer on `127.0.0.1` only. Switchboard runs on the same PC.
