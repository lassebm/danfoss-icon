# AGENTS.md

Guidance for coding agents (and contributors using them) working in this repo. End-user docs live
in [README.md](README.md) and [docs/](docs/); this file is about *working on the code*.

## What this is

An ESPHome external component (`esphome/components/danfoss_icon/`) that impersonates the Danfoss
Icon App Module on the controller's RJ45 RS-485 link and exposes the rooms to Home Assistant. See
the README for the full picture.

## Layout

- `esphome/components/danfoss_icon/` — the component (C++ runtime + Python codegen).
- `esphome/danfoss-icon.yaml` — the example / bring-up config. `secrets.yaml` is gitignored; copy
  `secrets.yaml.example`.
- `docs/` — public HARDWARE / PROTOCOL / INSTALL docs.
- `.clang-format` / `pyproject.toml` / `.yamllint` — root tooling configs mirroring upstream ESPHome
  (see Formatting & linting).
- `reverse-engineering/` — **gitignored, local-only.** Firmware dumps, Ghidra projects, captures,
  RE notes. Never published; never reference these files from tracked code or docs.

## Build & test

- Host protocol test (no hardware needed):
  `cd esphome/components/danfoss_icon && c++ -std=c++17 -o /tmp/dtest test_protocol.cpp && /tmp/dtest`
- Validate the example config: `cd esphome && esphome config danfoss-icon.yaml` (needs `secrets.yaml`).
- Full build: `esphome compile danfoss-icon.yaml`.

## Formatting & linting

Mirrors upstream ESPHome's toolchain. The configs (`.clang-format`, `.yamllint`, and the ruff
sections of `pyproject.toml`) are copies of upstream's, and the tool versions are pinned to
upstream's. **Run these before committing.** There is no CI to catch misses:

- **C++** — `uvx --from clang-format==23.1.3 clang-format -i esphome/components/danfoss_icon/*.h esphome/components/danfoss_icon/*.cpp`
- **Python** — `uvx ruff@0.17.5 format . && uvx ruff@0.17.5 check .`
- **YAML** — `uvx yamllint@1.38.0 .`

Use these pinned versions, not whatever is installed locally or the latest release. A newer tool can
stabilize a lint rule or reformat code, which changes results without any change here. After
touching `protocol.h`, also re-run the host protocol test above.

If a linter flags something new, check upstream's config before changing code. Upstream may already
ignore the rule. Sync the config rather than working around it.

## Architecture (start at `danfoss_icon.h`)

- `protocol.h` — pure C++, no ESPHome dependency, so it's host-testable: framing, CRC-16/MODBUS,
  frame scan, `build_read`/`build_write`, per-attribute value sizes, and the status/product-id
  name helpers.
- `DanfossIconHub` — owns the UART, a non-blocking single-outstanding-transaction engine, a tiered
  poll list, and a write queue. Slices each `0x0D` reply by attribute and dispatches to listeners.
- Entities (`climate`, `sensor`, `text_sensor`, `number`, `status`) implement `DanfossIconListener`
  (`on_attr`) and register which rooms/attributes they need polled.

## Conventions (keep consistent)

- **Terminology:** use **controller** everywhere (entities, YAML, docs, code). "master" appears
  only in the deliberate bridge notes (PROTOCOL.md and the `__init__.py` header) that map our term
  to Danfoss's "master controller" / "slave" naming. Don't reintroduce master/slave.
- **No RE references in published code/docs** — don't cite anything from the gitignored
  `reverse-engineering/` tree (notes, Ghidra symbols, capture/decoder scripts). Explain behaviour
  self-containedly.
- **ESPHome codegen:** declare child-entity IDs in the schema via
  `cv.GenerateID(...): cv.declare_id(...)`; core component imports are aliased (`sensor as sensor_`,
  …) because the same-named submodules shadow them.
- Otherwise, match the style of the surrounding code and docs.

## Keeping up with ESPHome releases

When bringing the component up to a new ESPHome release (or fixing a break caused by one):

- Read the release notes for **every** version since the last update, not just the latest. Start
  with the blog posts on esphome.io (upgrade checklist, breaking changes, developer-facing changes),
  and use the full changelogs or developers.esphome.io when you need more detail.
- **Use the replacement upstream recommends.** Don't use a shim or a local workaround. When
  something is removed, moved or deprecated, find what the release notes, the `ESPDEPRECATED`
  message, or the header comments point to, and migrate to that. For example, use the stack-based
  `*_to` / `snprintf` helpers instead of the heap-allocating ones now in `alloc_helpers.h`, and
  `make_entity_preference<T>()` instead of raw `make_preference(get_object_id_hash() ^ …)`. A
  successful compile isn't proof. Also check the headers for deprecations that still build.
- Update the example config, the docs and the Discover Config output for any new YAML requirements.
- Re-sync the tooling from upstream's `dev` branch:
  - Update the pinned versions in "Formatting & linting" from `requirements_test.txt` (ruff) and
    `requirements_dev.txt` (clang-format, yamllint).
  - Diff `.clang-format`, `.yamllint`, and the ruff sections of `pyproject.toml` against upstream's
    and adopt the changes.
  - Re-run the formatters and linters.
- Verify with a full `esphome compile` (check for warnings or deprecations from the component), the
  host protocol test, and the linters.

## Don't

- Commit `secrets.yaml`, the `.esphome/` build cache, or anything under `reverse-engineering/`.
- Change the hardware-validated protocol/transaction logic without a clear reason — it works against
  real hardware. Prefer additive changes; run the host protocol test after touching `protocol.h`.
