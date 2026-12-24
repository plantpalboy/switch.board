<p align="center"><img src="docs/banner.gif" width="100%" alt="switchboard: share one gpu between your programs. a typed dog sits on the one gpu and plugs its blue cable into one jack at a time"></p>

# Switchboard

**A Windows tray app that starts, stops and shares one GPU between your background programs.** Plain code, no AI.

If you run a bunch of local AI and GPU stuff on one PC (ComfyUI, Ollama, render jobs, batch scripts, little web
apps), they all fight over the same card. Switchboard gives them a queue: one GPU job at a time, each for a set time
or until it finishes, and it checks free RAM and GPU memory before anything starts.

<p align="center"><img src="docs/patch-bay.png" width="900" alt="The patch-bay window: a GPU cable runs to the program that has the GPU, with RAM and GPU memory bars, the queue and a log"></p>
<p align="center"><sub>The patch bay with demo programs: one job has the GPU, two more wait in the queue.</sub></p>

- **Tray icon** that shows who has the GPU (green: free or home program, amber: lent to a job, red: something stopped
  that nobody stopped).
- **Patch-bay window** styled like an old telephone exchange. Drag the GPU cable onto a program's jack to give it the
  next turn. Click a jack for Start / Stop.
- **Phone page** you can open from your phone on your home network (off the network by default, see below).
- **`switchboard` command** for scripts and AI agents: `switchboard status`, `start NAME`, `stop NAME`,
  `queue add NAME --for 30m`, `give NAME`, `give-back`, `free-gpu`.
- **Join files.** Each program gets a tiny `switchboard.toml`, so new programs join without touching Switchboard.
- **Optional home program.** If one app should hold the GPU most of the time (a renderer, a model server), it can
  lend the GPU to queued jobs through a small HTTP API. See [LEND_API.md](LEND_API.md). If you don't need that,
  skip it: the GPU is simply free and jobs take turns.
- **Ollama support** built in: Switchboard can unload Ollama's models to free the card before a job.

## What you need

- Windows 10 or 11
- Python 3.11 or newer ([python.org](https://www.python.org/downloads/), tick "Add Python to PATH")
- An NVIDIA GPU if you want the GPU memory check (`nvidia-smi` comes with the driver). Everything else works without one.

## Set it up

Open PowerShell in the folder where you keep projects:

```powershell
git clone <this repo's URL> switchboard
cd switchboard
python -m pip install -e .
copy config.example.toml config.toml
mkdir programs
```

Now tell Switchboard about your programs. Copy an example and edit it:

```powershell
copy examples\programs\comfyui.toml programs\
notepad programs\comfyui.toml
```

Each join file says how to start the program, how to find it, and whether it uses the GPU:

```toml
name = "ComfyUI"
start = { command = "python main.py --port 8188", cwd = "C:/AI/ComfyUI" }
process = "ComfyUI*main.py"   # text in its command line, so Switchboard can find and stop it
port = 8188                   # optional: Switchboard checks it answers
gpu = "heavy"                 # heavy, light or none
run_for = "30m"               # or "until-done"
needs_vram_gb = 8             # optional: free GPU memory it needs
needs_ram_gb = 6              # optional: free RAM it needs
```

A program can also start from a Windows scheduled task: `start = { task = "My Task Name" }`.
You can also put `switchboard.toml` inside each project's own folder and list those folders in `join_dirs` in
`config.toml`. There's a blank one in `examples/switchboard.toml.template`.

Check everything, then start the tray app:

```powershell
switchboard check
pythonw -m switchboard run
```

`switchboard check` lists every program it found and any problem with your files.

### Start it when you log in (optional)

Press Win+R, type `shell:startup`, and put a shortcut there with this target (change the folder):

```
pythonw.exe -m switchboard run
```

Set "Start in" to your switchboard folder.

## Using it

- **Queue a GPU turn:** right-click the tray icon, or `switchboard queue add ComfyUI --for 30m`.
- **Give a program the GPU next:** drag the cable onto its jack in the patch bay, or `switchboard give ComfyUI`.
- **End the current turn:** `switchboard give-back`.
- **Free the card from Ollama:** `switchboard free-gpu`.
- **Programs that grab the GPU on their own** (a nightly job, say): list them in `lock_while_running` in
  `config.toml` and the queue waits while they run.

## The phone page

By default the phone page only answers on this PC (`listen = "127.0.0.1"`). To open it from your phone, set
`listen = "0.0.0.0"` in `config.toml`. It then answers addresses in `allowed_networks` (your home network, and
Tailscale's range if you use it) and nothing else. Buttons on the page only work from the page itself, so other
websites can't press them.

Don't forward the port on your router. It's made for your own network, not the internet.

## Optional: a home program

Some people have one GPU app that should run all the time and only step aside for short jobs. Switchboard calls that
the home program. To set one up:

1. Your app answers the lend API in [LEND_API.md](LEND_API.md). If it's written in Python, copy
   [`examples/lend_api/gpu_lend.py`](examples/lend_api/gpu_lend.py) into it. It's about 100 lines with no
   dependencies.
2. Turn on `[home]` in `config.toml` and set its `url`, `name`, and (for Start / Stop) its `processes` and
   `start_task` or `start_command`.

Switchboard then asks for a lend before each GPU break, waits until your app says the GPU is free, runs the queued
jobs, and hands it back. Lends run out by themselves, so if Switchboard crashes your app gets the GPU back anyway.

## Tests

```powershell
python -m pip install -e .[test]
python -m pytest
```

The tests use a pretend PC, so they run anywhere, including CI on Windows and Linux.

## Still to do

- [ ] A standalone `.exe` so you don't need Python
- [ ] Priorities in the queue
- [ ] Quiet hours / night-only jobs
- [ ] Windows notifications
- [ ] Scheduled-task status is read in English; other Windows languages need a change
- [ ] A live GPU memory meter per program

Ideas and fixes are welcome, see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT, see [LICENSE](LICENSE).
