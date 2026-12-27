# AGENTS.md

Guidance for coding agents (and contributors using them) working in this repo. End-user docs live
in [README.md](README.md) and [docs/](docs/); this file is about *working on the code*.

## What this is

An ESPHome external component (`esphome/components/danfoss_icon/`) that impersonates the Danfoss
Icon App Module on the controller's RJ45 RS-485 link and exposes the rooms to Home Assistant. See
the README for the full picture.

A companion Home Assistant dashboard card lives in its own repo,
[danfoss-icon-card](https://github.com/lassebm/danfoss-icon-card). It presents the entities this
component creates and depends on how they are named (see Conventions).

## Layout

- `esphome/components/danfoss_icon/` — the component (C++ runtime + Python codegen).
- `esphome/danfoss-icon.yaml` — the example / bring-up config. `secrets.yaml` is gitignored; copy
  `secrets.yaml.example`.
- `docs/` — public HARDWARE / PROTOCOL / INSTALL docs.
- `tests/` — the test suite (see Build & test): `unit/` (C++ against `protocol.h`), `config/`
  (`esphome config` fixtures), `e2e/` (host build + simulated controller), and the pytest drivers.
  `script/test` runs it.
- `.clang-format` / `pyproject.toml` / `.yamllint` — root tooling configs mirroring upstream ESPHome
  (see Formatting & linting).
- `reverse-engineering/` — **gitignored, local-only.** Firmware dumps, Ghidra projects, captures,
  RE notes. Never published; never reference these files from tracked code or docs.

## Build & test

- **Test suite (no hardware needed):** `script/test`. It needs `uv` and a C++ compiler, and pins its
  Python deps (ESPHome included) in `tests/requirements.txt`. It runs:
  - `tests/unit/*.cpp`: host C++ tests of `protocol.h` (framing, CRC, slicing, wrap-safe deadlines).
  - `tests/config/`: `esphome config` on fixtures. `valid/` must pass; each `invalid/` file must
    fail with the message on its `# expect-error:` first line.
  - `tests/e2e/`: the real component built for ESPHome's `host` platform, its UART a pseudo-terminal
    driven by a simulated controller (`danfoss_sim.py`), checked over the native API
    (`aioesphomeapi`). The simulator models docs/PROTOCOL.md (its empty-slot replies follow the
    component's discovery code), so it catches regressions in the component, not protocol
    misunderstandings. Hardware still has the final say.
  - `script/test --all` also compiles the example config for the ESP32-C3 and fails on compiler
    warnings in the component. It's slow the first time while the toolchain downloads.
  - Extra arguments go to pytest, e.g. `script/test -k preset`.
- Only the unit test:
  `c++ -std=c++17 -Wall -Wextra -Werror -o /tmp/dtest tests/unit/test_protocol.cpp && /tmp/dtest`.
- Validate the example config: `cd esphome && esphome config danfoss-icon.yaml` (needs
  `secrets.yaml` with a real `api_encryption_key`: `openssl rand -base64 32`).
- Full build: `esphome compile danfoss-icon.yaml`.
- Keep `.cpp` files that aren't firmware out of `esphome/components/`. ESPHome compiles every source
  in a component directory into the firmware.
- When you change behaviour, add or extend an e2e test. When you add a config option or a validation
  rule, add a config fixture.

## Formatting & linting

Mirrors upstream ESPHome's toolchain. The configs (`.clang-format`, `.yamllint`, and the ruff
sections of `pyproject.toml`) are copies of upstream's, and the tool versions are pinned to
upstream's. **Run these before committing.** CI (`.github/workflows/ci.yml`) runs the same checks
plus `script/test --all`, but catching misses locally is faster:

- **C++** — `uvx --from clang-format==23.1.5 clang-format -i esphome/components/danfoss_icon/*.h esphome/components/danfoss_icon/*.cpp tests/unit/*.cpp`
- **Python** — `uvx ruff@0.17.7 format . && uvx ruff@0.17.7 check .`
- **YAML** — `uvx yamllint@1.38.0 .`
- **ESPHome conventions** — `script/lint-upstream`: upstream's own custom lint
  (`script/ci-custom.py`: `DOMAIN`, `CONF_*` constants from `esphome.const`, log tags, braces around
  log calls, no `ESP_LOG*` in headers, ...) at the ESPHome version pinned in
  `tests/requirements.txt`. It needs `uv` and network access the first time (the script is cached
  under `tests/.build/`). A line that must stay as it is gets a `NOLINT` comment, as upstream does.

Use these pinned versions, not whatever is installed locally or the latest release. A newer tool can
stabilize a lint rule or reformat code, which changes results without any change here. After
touching `protocol.h`, also re-run the test suite (`script/test`).

If a linter flags something new, check upstream's config before changing code. Upstream may already
ignore the rule. Sync the config rather than working around it.

## Architecture (start at `danfoss_icon.h`)

- `protocol.h` — pure C++, no ESPHome dependency, so it's host-testable: framing, CRC-16/MODBUS,
  frame scan, `build_read`/`build_write`, per-attribute value sizes, and the status/product-id
  name helpers.
- `DanfossIconHub` — owns the UART, a non-blocking single-outstanding-transaction engine, a tiered
  poll list, and a write queue. Slices each `0x0D` reply by attribute and dispatches to listeners.
- Entities (`climate`, `sensor`, `text_sensor`, `number`) implement `DanfossIconListener`
  (`on_attr`) and register which rooms/attributes they need polled.
- `status` and `outputs` are listeners too, but not entities. They combine several attributes and
  feed plain core entities: `status` a room's or controller's Problem and Fault, `outputs` a room's
  Heating Demand and, through `status`, its output errors.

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
- **Entity names and state text are an interface.** The companion dashboard card
  ([danfoss-icon-card](https://github.com/lassebm/danfoss-icon-card), a separate repo) has no other
  way to tell the entities apart, so it finds them by the entity ids Home Assistant derives from the
  names assigned in `__init__.py` (`Battery`, `Floor`, `Floor Sensor Mode`, `Room Temperature`,
  `Fault`, `Problem`, `Outputs`, `Controller`, `All Rooms Mode`, `Connection`) and reads some state
  text (`OK`, the `Floor` mode, the `#1, #3` outputs format, the `1`–`3` controller number, the All
  Rooms Mode options). It also relies on how entities are named and grouped (`<room> <Name>` on the
  node; bare names on a room's sub-device) and on the climate presets, modes and action. The full
  list is in the card's AGENTS.md. Changing any of this breaks the card for existing users: avoid
  it, and when it is needed, change the card's `src/discovery.ts` in step. The card matches on name
  endings, so don't let a new entity's name end in one of these (such as `Output Fault`).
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
  - Re-run the formatters and linters. `script/lint-upstream` follows the ESPHome pin by itself, so
    a new release can bring new convention checks.
- Bump the GitHub Actions in `.github/workflows/ci.yml` to their latest major versions.
- Verify with a full `esphome compile` (check for warnings or deprecations from the component), the
  test suite (`script/test --all`), and the linters.

## Don't

- Commit `secrets.yaml`, the `.esphome/` build cache, or anything under `reverse-engineering/`.
- Change the hardware-validated protocol/transaction logic without a clear reason — it works against
  real hardware. Prefer additive changes, and run the test suite after touching it.
