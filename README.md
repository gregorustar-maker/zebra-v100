<p align="center"><img src="docs/assets/zebra-v100-mascot.jpg" alt="Zebra V100 Mascot" width="760"></p>

# Zebra V100 1.2.0 — Возвращаем к жизни списанные Tesla V100 с битой памятью / Rescue Retired Tesla V100 GPUs with Bad HBM2

[Простыми словами](#plain-ru) · [In Plain English](#plain-en) · [Updating / Как обновиться](#updating) · [Install / Установка](#setup) · [First start / Первый старт](#timings) · [Inspector](#zebra-v100-inspector) · [Results / Замеры](#measured) · [Registry / Реестр](#community) · [Technical Details / Для инженеров](#english)

[Русская памятка](README.ru.md) · [How it works / Принцип работы](docs/HOW_IT_WORKS.md) · [Clean install / Чистая установка](docs/CLEAN_INSTALL_GUIDE.md) · [Rescue matrix / Возможности](docs/RESCUE_CAPABILITIES.md)

---

<a id="plain-ru"></a>

## Простыми словами: зачем это нужно и как работает

На вторичном рынке за копейки продаются тысячи серверных видеокарт **Tesla V100**, списанных из дата-центров как «мёртвые». У большинства таких карт абсолютно живой графический чип, исправны тензорные ядра и скоростная шина NVLink, но **повреждён один участок видеопамяти HBM2**.

**Драйвер подходит для любых модификаций Tesla V100:** на **16 ГБ и 32 ГБ**, обычных **PCIe**, серверных **SXM2** (включая переходники `SXM2 → PCIe`) и **FHHL** — как для **одной карты** в обычном домашнем компьютере, так и для сборок из нескольких карт (до 16 штук, в том числе вперемешку 16 и 32 ГБ).

**Почему на стандартном драйвере NVIDIA такая карта превращается в кирпич?**
Внутри каждой V100 с завода зашит крошечный «чёрный список» всего на **64 битые ячейки**. Проблема в том, что память HBM2 устроена полосами — прямо как окрас у зебры: когда выходит из строя хотя бы одна дорожка памяти, ошибки рассыпаются сразу на **сотни тысяч мелких кусочков по 4 килобайта** по всему объёму. Заводской список на 64 записи мгновенно забивается под завязку, после чего обычный драйвер NVIDIA просто отказывается запускать карту целиком (`RmInitAdapter failed`) или роняет любую программу при обращении к памяти. Из-за потери 2–4 гигабайт пропадает вся 32-гигабайтная видеокарта.

**Как это чинит наш драйвер Zebra V100?**
Мы убрали потолок в 64 ячейки и перенесли обход битой памяти прямо внутрь открытого драйвера для Linux — без пайки и без перепрошивки самой карты:

1. **Один раз проверяет память при установке (~4–8 минут на карту).** Драйвер сам прощупывает каждый кусочек памяти по 4 КБ, находит все повреждённые места (хоть миллион штук) и сохраняет на диск персональный «паспорт» этой конкретной платы по её серийному номеру.
2. **Выдаёт программам только живую память.** Когда вы запускаете нейросети (`llama.cpp`, `vLLM`, `PyTorch`) или любые вычисления CUDA, драйвер незаметно обходит все битые участки. Программам не нужны никакие патчи — «мёртвая» карта на 32 ГБ просто оживает и стабильно работает как здоровая видеокарта, например, на **27–31 ГБ** со всеми ядрами и NVLink.
3. **Со второго запуска взлетает за доли секунды.** При всех следующих включениях и перезагрузках компьютера память заново не сканируется — драйвер читает готовый паспорт с диска за **~0,07 секунды**. А если в этом же компьютере стоит обычная видеокарта (`RTX 3090 / 4090 / 5090`), она спокойно работает рядом на своём стандартном драйвере.

> На нашем стенде четыре такие списанные 32-гигабайтные платы дали **114,2 ГБ** чистой живой памяти (**112 ГБ** протестировано под одновременной полной нагрузкой с **нулём ошибок**) и крутят локальные языковые модели в связке по NVLink.

---

<a id="plain-en"></a>

## In Plain English: What Zebra Does & How It Saves "Dead" V100s

Thousands of retired **Tesla V100** server GPUs sit on the used market for cheap, written off as "broken." On most of these boards, the GPU silicon, Tensor Cores, and NVLink 2.0 work fine — they just have **a damaged stripe in their HBM2 memory**.

**Works with any Tesla V100 variant:** **16 GB and 32 GB**, standard **PCIe**, **SXM2** (including `SXM2-to-PCIe` adapters), and **FHHL** — whether you have a **single card** in a desktop PC or a multi-GPU rig (up to 16 cards, including mixed 16/32 GB setups).

**Why does the stock NVIDIA driver give up on them?**
Every V100 has a tiny built-in factory blacklist (`InfoROM PBL`) that can hold only **64 bad memory pages**. Because HBM2 interleaves memory addresses across channels like stripes on a zebra, one faulty lane scatters **hundreds of thousands of tiny 4 KB bad spots** across the card. That 64-slot hardware list fills up instantly — and the stock NVIDIA driver either refuses to start the board at all (`RmInitAdapter failed`) or crashes as soon as an app hits a bad address. Losing 2–4 GB of memory bricks the entire 32 GB card.

**How does Zebra V100 fix it?**
We removed the 64-page ceiling by moving bad-memory isolation directly into an open-source Linux kernel driver — no soldering and no VBIOS/InfoROM flashing required:

1. **Scans the card once on first install (~4–8 minutes per GPU).** Zebra tests every 4 KB chunk of memory, maps out every bad spot (even a million+ pages), and saves a permanent "passport" file on disk tied to the card's serial number.
2. **Hands your apps only the healthy memory.** When you run `llama.cpp`, `vLLM`, `PyTorch`, or any CUDA workload, the driver transparently skips every bad 4 KB frame. Your software doesn't need any changes — a written-off 32 GB board simply comes back to life as a stable **27–31 GB** CUDA GPU with full Tensor Cores and NVLink.
3. **Boots in a split second ever after.** On every subsequent boot or restart, Zebra loads the saved passport from disk in **~0.07 seconds** per card. And if you have a regular desktop GPU (`RTX 30 / 40 / 50 series`) in the same PC, Hybrid mode keeps your RTX card running normally on its stock driver.

> In our lab, four retired 32 GB SXM2 boards yielded **114.2 GiB** of clean usable VRAM (**112.06 GiB** stressed simultaneously to the last kilobyte with **zero errors**) running multi-GPU LLMs over NVLink 2.0.

---

<a id="updating"></a>

## v1.2.0: faster prompt processing / быстрее читаем промпты

On a V100 with bad HBM2 pages, Zebra now puts whole healthy 64 KiB frames first and maps each one with a single GPU page-table entry instead of sixteen 4 KiB entries. On dense models where 4 KiB TLB misses used to bottleneck prefill, `llama-bench` prompt processing jumped from `160` to `1455 tok/s` (~9x) on a 14B Q5_K_M model and from `20.1` to `664.3 tok/s` (**33x faster**) on dense Qwen3.8 27B Q4 on our 32 GB SXM2 board. MoE models also gain around 6 to 8% on short prompts (`5027 tok/s` across 4x V100 over NVLink) and up to 50% on very long context. Big thanks to [@opastorello](https://github.com/opastorello) for [PR #6](https://github.com/gregorustar-maker/zebra-v100/pull/6). Fresh git builds also create `reports/` automatically now.

The module option `v100_zebra_frame_share=60` (default) sets the target percentage of free clean 64 KiB frames one bulk allocation takes first (`1..100`, leaving room for KV cache and working buffers). Set `v100_zebra_frame_share=0` to switch back to the old 4 KiB behavior.

На картах с битой памятью Zebra теперь сначала отдает целые здоровые блоки по 64 КиБ одной записью таблицы страниц вместо шестнадцати мелких кусочков по 4 КиБ. На плотных моделях, где раньше все упиралось в мелкие страницы, чтение промптов в `llama-bench` ускорилось с `160` до `1455 tok/s` (в 9 раз) на модели 14B и с `20.1` до `664.3 tok/s` (**в 33 раза**) на плотной Qwen3.8 27B на нашей плате SXM2 32 ГБ. На MoE моделях прирост около 6..8% на коротких запросах (`5027 tok/s` на связке из 4 карт по NVLink) и до 50% на длинных диалогах. Большое спасибо [@opastorello](https://github.com/opastorello) за [PR #6](https://github.com/gregorustar-maker/zebra-v100/pull/6). При сборке из git папка `reports/` теперь создается сама.

Параметр модуля `v100_zebra_frame_share=60` (по умолчанию 60%) задает долю целых 64 КиБ блоков под первое крупное выделение памяти, чтобы быстрые страницы оставались и под контекст диалога (`0` возвращает старый режим 4 КиБ).

## Updating / Как обновиться

**1.1.1+** — check without root, then install the latest stable release / проверить без root и установить последний стабильный релиз:

```bash
zebra-v100 update --check
sudo zebra-v100 update
```

**1.0.x / 1.1.0** — no `update` command yet? Run this once to download and verify 1.2.0. **Do not uninstall.** Valid `.zmap` passports stay in place: no repeat 8-minute calibration.

**Если вы установили 1.0.x или 1.1.0**, команды `update` ещё нет. Скопируйте одну строку ниже. Она скачает 1.2.0, проверит SHA-256 и установит поверх старой версии. **Ничего не удаляйте.** Паспорта `.zmap` сохранятся, с действующим паспортом **8-минутная перекалибровка не нужна**.

```bash
(cd "$(mktemp -d)" && u=https://github.com/gregorustar-maker/zebra-v100/releases/download/v1.2.0 && f=zebra-v100-1.2.0-linux-x86_64.tar.gz && curl -fsSLO "$u/$f" && curl -fsSLO "$u/SHA256SUMS" && sha256sum -c SHA256SUMS && tar xzf "$f" && cd zebra-v100-1.2.0 && sudo ./install.sh --yes)
```

**Git clone** — from your checkout / из каталога репозитория:

```bash
git pull && sudo ./install.sh --yes
```

Zebra builds the module before switching. Idle cards reload immediately. If CUDA is running or idle status is uncertain, the old module stays loaded. Once jobs finish, reboot or run the command below. With no cards present the update is disk-only. Backups: `/var/lib/zebra-v100/rollback-*/`.

Сначала Zebra собирает новый модуль. Если карты свободны, драйвер перезапустится сам. Если карты заняты или занятость нельзя проверить, задачи продолжат работать со старым модулем. Дождитесь окончания работы, затем перезагрузитесь или выполните команду ниже. Если карты сняты, обновятся только файлы на диске. Резервная копия: `/var/lib/zebra-v100/rollback-*/`.

```bash
sudo zebra-v100 down && sudo zebra-v100 up
```

`--yes` skips confirmation. `--repo owner/name` selects a **trusted** publisher: both the installer and its checksum come from that repository. / `--yes` пропускает подтверждение. С `--repo owner/name` указывайте только **доверенный** репозиторий: он поставляет и установщик, и контрольную сумму.

<a id="english"></a>

## Technical Overview (English)

A Tesla V100 with a striped HBM2 fault can lose the use of an entire 16 or 32 GiB board while most memory, Tensor Cores and NVLink 2.0 still work. Interleaving spreads a single bad stack or subchannel across many addresses. A 64-entry InfoROM page blacklist (PBL) cannot describe a million scattered 4 KiB pages. Stock initialization may fail with `RmInitAdapter failed`; Xid 31/63/94 are reasons to investigate, **not** a diagnosis. If the damage is local, retaining 75–96% of nominal capacity may be practical. There is no reliable fleet-wide recovery rate.

Zebra is an experimental Rust/C kernel driver based on the MIT `nvidia-driver-rs` clean-room implementation, paired with **580.178.04** userspace. Instead of asking applications to avoid bad addresses, it excludes physical frames in the MMU/RM/UVM allocation path. Each GPU gets its own bitmap, keyed on disk by InfoROM OBD or, where supported, fuse ECID (`.zmap` v2). The design supports 1–16 headless GV100s, odd counts and mixed 16/32 GiB capacities. Hardware data below is for **four SXM2 32 GiB boards**, not every SKU. No InfoROM flash or native Windows driver.

- **Dedicated:** the cluster owns the usual `/dev/nvidia*` interface. Stock modules must be free to unload.
- **Hybrid:** `nvidia.ko` keeps the adjacent RTX; `nvidia_rs` binds only eligible GV100s. `run` and `smi` use an isolated mount namespace. No routine reboot or global replacement of RTX nodes. Target: RTX 30/40/50 with matching driver; measured with a 4090. This is not a security sandbox.
- **Cold qualification:** stock first, bounded per-board retry after an attributable failure, then persistence only after CUDA readback. **Open-loop is not measured 300 W regulation.**

<a id="русский"></a>

## Техническое устройство (Русский)

При полосатом дефекте HBM2 («зебре») один стек или подканал может вывести из эксплуатации всю Tesla V100 на 16 или 32 ГиБ. Из-за чередования адресов дефект затрагивает множество несмежных страниц. В аппаратную таблицу InfoROM PBL на 64 записи не поместится миллион таких страниц. Стоковый драйвер может сообщить `RmInitAdapter failed`; Xid 31/63/94 — повод для диагностики, но не доказательство неисправности HBM2. При локальном дефекте могут остаться рабочими 75–96% памяти, Tensor Cores и NVLink 2.0. Доля спасаемых карт в целом неизвестна.

Zebra — экспериментальный драйвер ядра на Rust/C на основе clean-room проекта `nvidia-driver-rs` (MIT) под userspace **580.178.04**. Драйвер исключает физические страницы по 4 КиБ на уровне распределения памяти MMU/RM/UVM. Приложению не нужна карта дефектов. У каждой платы свой паспорт `.zmap` v2 по OBD из InfoROM или, при поддержке, по ECID из аппаратных предохранителей. Расчётный диапазон — 1–16 GV100 без мониторов, в том числе нечётные группы и смеси 16/32 ГиБ. Физические измерения ниже относятся только к четырём SXM2 32 ГиБ. InfoROM не прошивается. Нативного драйвера Windows нет.

- **Dedicated:** прямой доступ через `/dev/nvidia*`. Штатные модули должны быть свободны для выгрузки.
- **Hybrid:** соседняя RTX остаётся на `nvidia.ko`, а `nvidia_rs` получает только подходящие GV100. `run` и `smi` используют отдельное пространство монтирования без глобальной подмены узлов RTX и штатно без перезагрузки. Цель — RTX 30/40/50 с совместимым драйвером, проверена 4090. Это не защитная песочница.
- **Автоподбор:** сначала штатный режим, затем ограниченный повтор только для платы с подтверждённым сбоем. Сохранение после проверки CUDA. **Без измерения мощности соблюдение 300 Вт не гарантируется.**

## What can Zebra rescue? / Что можно восстановить?

Start with `zebra-v100 doctor` (read-only, no driver load). **Conditional** features require a compatible module, board and topology; the CLI alone cannot enable them. / Начните с `zebra-v100 doctor` (только чтение, без загрузки драйвера). **Условные** возможности зависят от модуля, платы и топологии; одной установки CLI недостаточно.

| Symptom / Симптом | English | Русский |
|---|---|---|
| HBM2 stripes / Полосы HBM2 | Beyond the 64-entry PBL: one bit per 4 KiB PFN, sector/ECC guards, fragmented placement. `zmap merge` retains both observations; RM quarantine has an opt-in PFN self-test. | За пределами 64 записей PBL: бит на 4 КиБ, защита секторов и полос ECC, размещение по частям. `zmap merge` сохраняет оба наблюдения; доступен тест карантина PFN в RM. |
| Missing OBD / Нет OBD | Conditional ECID fallback and deep scan on cache MISS with corrupt PBL; not a replacement for VBIOS. | При поддержке модулем — ключ ECID и глубокий скан при MISS с повреждённой PBL. Не замена VBIOS. |
| PMGR / Xid 62 | Conditional boot-rail operation without measured power. **A 1 Hz thermal guard does not enforce 300 W.** | При соблюдении условий — работа без измерения мощности. **Термозащита 1 Гц не гарантирует лимит 300 Вт.** |
| Marginal clocks / Нестабильность частот | Cap XBAR/NVD/SYS separately from GPC. HBM2 step-down to 702 MHz is conditional. | Ограничение XBAR/NVD/SYS отдельно от GPC. Понижение HBM2 до 702 МГц требует включения rescue. |
| NVLink 2.0 / PCIe | Conditional isolation of one bad link; test remaining routes, BAR1 P2P and VFIO separately. | При поддержке — изоляция дефектного линка. Отдельно проверяйте оставшиеся маршруты, BAR1 P2P и VFIO. |
| RTX + V100 | Hybrid namespace keeps RTX 30/40/50 on stock. V100S-class 1107 MHz is an optional healthy-board experiment only. | Отдельное пространство монтирования сохраняет RTX 30/40/50 на штатном драйвере. 1107 МГц уровня V100S — эксперимент только для исправных плат. |
| No enumeration / Карты нет на PCIe | Software cannot repair a shorted VRM, blown fuse or broken BGA connection. | Программа не устранит замыкание VRM, сгоревший предохранитель или обрыв BGA. |

**Scans overwrite VRAM. ECC is disabled by the packaged policy. Verify against a CPU reference.** / **Скан перезаписывает VRAM. Политика пакета отключает ECC. Сверяйте результаты с эталоном на CPU.**

[Full rescue matrix, limits and commands / Полная матрица, ограничения и команды](docs/RESCUE_CAPABILITIES.md)

## Zebra V100 Inspector

<p align="center"><img src="docs/assets/zebra-v100-inspector.png" alt="Zebra V100 Inspector" width="820"></p>

Live window with a synthetic Board ID for privacy. Images are in the Git repository only. / Реальное окно с синтетическим Board ID вместо серийного номера. Иллюстрации доступны только в Git-репозитории.

```sh
zebra-v100 gui
zebra-v100 info --json
zebra-v100 info --sysroot ./snapshot
zebra-v100 doctor --json
zebra-v100 zmap merge first.zmap second.zmap combined.zmap
```

Python ≥3.9, stdlib; Tk optional. No display or Tk: `gui` prints `info`. The local JSON contains board IDs. `—` / `null` indicates missing telemetry, not a zero. Bar and totals refer to the PFN map before RM reservations. The session count measures observed FBPA SBE/DBE increases, not unique pages. The explicit test PFN is counted separately.

Окно и `info` читают один снимок sysfs/hwmon. Вкладки показывают адаптер, датчики 1 Гц, шину и сводку карантина. Экспорт JSON содержит идентификаторы плат. `--sysroot` указывает на корень доверенного снимка с подкаталогом `sys/`. Без дисплея или Tk доступна та же текстовая сводка. Пропуски не означают исправность. Показания частоты не подменяются заданной целью NDIV.

The GUI and `info` read the same sysfs/hwmon snapshot. Use a trusted snapshot root containing `sys/` with `--sysroot`. The displayed frequency is not inferred from the NDIV target. / Нужен Python ≥3.9, Tk необязателен. `—` и `null` означают отсутствие данных, не ноль. Объём указан до резервов RM. Счётчик сеанса отражает прирост FBPA SBE/DBE, а не число уникальных страниц. Тестовый PFN учитывается отдельно.

<a id="measured"></a>

## Measured / Измерено

**Earlier hardware measurements / Ранее полученные результаты на оборудовании** — 4 × Tesla V100-SXM2-32GB, Fedora 43, hybrid, RTX 4090 on the stock driver / на штатном драйвере 580.178.04. GPU-0 … GPU-3 are test labels, not stable device addresses / условные обозначения, не постоянные адреса устройств.

| GPU | Excluded PFNs / Исключено сканом | PBL extra / Ещё по PBL | Live GiB (%) | Max tested CUDA alloc / Проверено CUDA, GiB | Profile / Профиль | FP16 TFLOPS |
|---|---:|---:|---:|---:|---|---:|
| GPU-0 | 1,114,924 | +0 | 27.75 (86.71%) | 27.21 | stock | 62.84 |
| GPU-1 | 262,294 | +4 | 31.00 (96.87%) | 30.44 | stock | 63.40 |
| GPU-2 | 1,049,451 | +4 | 28.00 (87.49%) | 27.46 | `xbar_ndiv=74` | 38.76 |
| GPU-3 | 1,181,094 | +1 | 27.49 (85.92%) | 26.96 | stock | 62.61 |
| **Total / Итого** | **3,607,763** | **+9** | **114.24** | **112.06** | | **227.61** |

**EN.** The scan excluded **3,607,763** 4 KiB frames; the InfoROM page blacklist added nine more. Live is usable capacity before resource manager (RM) reservations, not one pooled allocation. Totals use unrounded values. The maximum-allocation test held **112.06 GiB simultaneously** across four devices, checked four address patterns and reduced allocation size down to 64 KiB. Only 464 / 2,856 / 4,148 / 180 KiB remained free respectively.

**RU.** Скан исключил **3 607 763** фрейма по 4 КиБ, поверх них чёрный список InfoROM добавил ещё девять. Live — доступный объём до резервов менеджера ресурсов (RM), а не единая область памяти. Итоги рассчитаны до округления. Тест удерживал **112,06 ГиБ одновременно** на четырёх устройствах, проверял четыре адресных шаблона и уменьшал размер блока до 64 КиБ. Свободными остались соответственно 464 / 2 856 / 4 148 / 180 КиБ.

**Why GPU-2 differs / Почему выделяется GPU-2.** On stock clocks GPU-2 passed the short CUDA check but failed sustained full-VRAM testing. A manual **XBAR 555 MHz** cap restored stability in the tests with the hardware PMGR wattmeter active. **0 errors and 0 Xid** refer to both final runs with that profile. An earlier boot logged one Xid 62 before Zebra bound the cards. This setting is not a general recommendation.

На штатных частотах GPU-2 прошла короткую проверку CUDA, но дала ошибки при длительной нагрузке на весь доступный объём VRAM. После ручного ограничения **XBAR до 555 МГц** карта прошла испытания, аппаратный ваттметр PMGR работал. **0 ошибок и 0 Xid** — результат обоих итоговых прогонов с этим профилем. При одной из предыдущих загрузок до привязки Zebra был один Xid 62. Это не рекомендация применять такой профиль ко всем картам.

| Test / Тест | Result / Результат |
|---|---|
| NVLink 2.0 | **6/6 NV2** pairs, 24 active endpoints / пар, 24 активных конца. 64 × 128 MiB per direction / на направление. |
| P2P, one way / В одну сторону | **48.19–48.28 GB/s** from stock GPUs (9 directions, including transfers to GPU-2) / от штатных карт (9 направлений, включая передачу на GPU-2); **41.97–42.17 GB/s** from GPU-2 / от GPU-2 (XBAR 555 MHz). |
| FP16 Tensor GEMM, 8192³ | **227.61 TFLOPS** summed, FP32 accumulation / сумма по картам, накопление FP32. GPU sensors / датчики GPU: **31–37 °C** across idle and load / от простоя до нагрузки. |
| `Qwen3-30B-A3B-Instruct-2507-Q5_K_M` · `llama-bench -ngl 99 -sm layer` | **pp1024 = 2,649.0 tok/s** (prompt processing / обработка запроса), **tg128 = 85.46 tok/s** (generation / генерация). Four GPUs together / на всю группу. |

```sh
llama-bench Qwen3-30B-A3B-Instruct-2507-Q5_K_M.gguf -ngl 99 -sm layer -ts 1/1/1/1 -p 1024 -n 128 -r 4
```

<a id="setup"></a>

## One-command setup / Автопилот

**Read first.** For a fresh installation on a recoverable Linux x86_64 systemd host, use a private, empty directory. Stop GPU clients, VMs and containers. Have a recovery console. **The first scan overwrites VRAM. ECC is disabled.** Do not detach a display, a VFIO device or a board with active DMA. Check cooling, power, BAR1, IOMMU and Secure Boot before starting. For upgrades or boards requiring a known profile, follow the [installation guide](docs/CLEAN_INSTALL_GUIDE.md) first.

**Перед запуском.** Для чистой установки на восстановимом Linux x86_64 с systemd используйте пустой каталог, недоступный для записи другим. Остановите клиентов GPU, ВМ и контейнеры, подготовьте запасную консоль. **Первый скан перезаписывает VRAM. ECC отключена.** Не отвязывайте дисплей, устройство VFIO или плату с активным DMA. Проверьте охлаждение, питание, BAR1, IOMMU и Secure Boot. При обновлении или необходимости заранее задать профиль сначала прочтите [инструкцию](docs/CLEAN_INSTALL_GUIDE.md).

Run line by line. **Stop if any step fails**; compare with a trusted digest before extraction. A checksum from the same source detects a bad download, not a compromised source. Review the dry run before `sudo`. / Выполняйте построчно. **При любой ошибке остановитесь.** До распаковки сверьтесь с доверенным хешем. Сумма из того же источника выявляет ошибку скачивания, но не компрометацию источника. До `sudo` изучите план.

```sh
curl -fLO https://github.com/gregorustar-maker/zebra-v100/releases/download/v1.2.0/zebra-v100-1.2.0-linux-x86_64.tar.gz
curl -fLO https://github.com/gregorustar-maker/zebra-v100/releases/download/v1.2.0/SHA256SUMS
sha256sum -c SHA256SUMS
tar xzf zebra-v100-1.2.0-linux-x86_64.tar.gz
cd zebra-v100-1.2.0
./install.sh --dry-run
sudo ./install.sh
```

**EN.** `--dry-run` shows a plan, not a hardware test. Confirmation (or `--yes` / `-y`, required without a TTY) authorizes system changes and the NVIDIA license option. Use only trusted sources and licensed inputs. Online setup uses apt, dnf or pacman for missing dependencies and sets up isolated Rust if necessary. It checks the kernel object inside the NVIDIA `.run`, **not the authenticity of the entire executable**. Hybrid requires a compatible stock stack; a busy desktop can defer activation to reboot. In dedicated mode replacing an incompatible stack can stop the GUI and requires separate consent.

**RU.** `--dry-run` показывает план, а не исправность оборудования. Подтверждение (или `--yes` / `-y`, обязательно без TTY) разрешает изменения системы и опцию принятия лицензии NVIDIA. Используйте доверенные исходники и лицензионные компоненты. Онлайн-установщик ставит зависимости через apt, dnf или pacman и при необходимости изолированный Rust. Он проверяет объект ядра внутри NVIDIA `.run`, **а не подлинность всего исполняемого файла**. В hybrid нужен совместимый штатный стек, занятый рабочий стол может отложить старт до перезагрузки. В dedicated замена несовместимого стека может остановить GUI и требует отдельного согласия.

**Offline / Без сети:** `./install.sh --offline --dry-run` → `sudo ./install.sh --offline`. Preinstall dependencies, Rust target, matching NVIDIA 580.178.04 userspace and hybrid module; unload nouveau and provide local `.run` or `gv100.fw`. / Заранее установите зависимости, Rust с целевой платформой, userspace NVIDIA 580.178.04 и модуль этой версии для hybrid. Выгрузите nouveau, подготовьте локальный `.run` или `gv100.fw`. [Prerequisites, verification and rollback / Подготовка, приёмка и удаление](docs/CLEAN_INSTALL_GUIDE.md).

Installation log / Журнал установки: `/var/log/zebra-v100-install.log`. After activation, with the group idle / После запуска на свободной группе:

```sh
zebra-v100 status
zebra-v100 smi -L
zebra-v100 zmap list
sudo ./packaging/verify-clean-install.sh --cycle
```

`--cycle` restarts the service; it is not a memory stress test. / `--cycle` перезапускает службу и не заменяет стресс-тест памяти.

| Command / Команда | Purpose / Назначение |
|---|---|
| `zebra-v100 gui` / `info [--json]` / `doctor [--json]` | Inspector / Диагностика |
| `zebra-v100 status` | Bindings and live capacity before RM reservations / Привязка и объём до резервов RM |
| `zebra-v100 smi -L` | List the cluster / Список карт кластера |
| `zebra-v100 run -- ./my-cuda-app` | Run on GV100 / Запуск на GV100 |
| `sudo zebra-v100 profile list` | Saved policy; see [set/clear](docs/CLEAN_INSTALL_GUIDE.md) / Сохранённые профили |
| `zebra-v100 zmap list` | Validate stored maps / Проверка паспортов |
| `sudo zebra-v100 calibrate --serial SERIAL` | Destructive; restarts the group / Перезапуск группы, разрушительный скан одной карты |
| `sudo ./uninstall.sh` | Remove and back up maps / Удаление с резервной копией паспортов |

<a id="timings"></a>

## First-Run Timings: Why Initial Calibration Takes Minutes (Not a Hang!) & Sub-Second Cached Boots / Тайминги первого запуска: почему первичная калибровка идёт долго (это не зависание!) и мгновенный старт со второго раза

**EN.** `zebra-v100.service` is a systemd oneshot. The installer waits for it, but the driver reports progress to the **kernel journal**, not the installer terminal. A quiet terminal is normal while the counters advance. On four 32 GiB cards, allow about **35 minutes for the first service start**. A cache hit takes a fraction of a second **per card**, not for the whole OS.

**RU.** `zebra-v100.service` — служба systemd типа oneshot. Установщик ждёт её завершения, а драйвер пишет ход проверки **в журнал ядра**, а не в окно установки. Если счётчики растут, тишина в первом окне нормальна. На четырёх платах по 32 ГиБ отведите **около 35 минут на первый старт службы**. Доли секунды при попадании в кэш относятся **к одной карте**, а не к загрузке ОС.

| Stage / Этап | Typical budget / Ориентир | Earlier lab data / Ранее на стенде |
|---|---|---|
| OS packages / Пакеты ОС | ~3 s with most dependencies present / если почти всё установлено | 3.033 s |
| Isolated Rust 1.100.0 + `x86_64-unknown-none` / Изолированный Rust и цель | ~14 s | 14.010 s |
| NVIDIA 580.178.04 `.run` (~378 MiB), download & input checks / Загрузка и проверка компонентов | ~15–60 s | 15.496 s download + 1.065 s checks / загрузка + проверки |
| DKMS `no_std` fat-LTO build, sign, install / Сборка, подпись, установка | ~110 s on a fast CPU; 3–5 min on older Xeons / на быстром CPU; на старых Xeon — 3–5 мин | 65.097 s build + sign, 44.589 s install + hooks |
| **First cold HBM2 deep calibration (cache MISS)** / **Первый глубокий скан**, 1 × 32 GiB | **~7.5–8.5 min (465–500 s)** | 499.8 / 465.5 / 470.8 / 477.1 s (GPU-0 … GPU-3) |
| MISS, 1 × 16 GiB | **~3.5–4.5 min** | Estimate, not tested here / Оценка, на стенде не измеряли |
| First service start including CUDA / Первый старт службы с CUDA, 4 × 32 GiB | **~35 min (2,087 s)** | 2,086.988 s |
| **Every subsequent boot / service restart (cache HIT from `.zmap` v2)** / **Повторный старт с действующим паспортом** | **0.06–0.10 s (60–100 ms)** per card / на карту | 63 / 74 / 75 / 76 ms |
| Full service on OS reboot, 4 HITs / Вся служба при перезагрузке ОС, 4 HIT | **~5.4 s** | 5.356 s; warm service cycle / цикл без перезагрузки: 0.631 s |

### Watch progress / Как следить за ходом проверки

In a second terminal or console / Во втором терминале или консоли:

```sh
sudo journalctl -kf
```

Example, abbreviated; roughly one 4 GiB update every 25–30 s during a sweep, not a timeout. / Сокращённый пример: во время прохода отметки через 4 ГиБ могут появляться примерно раз в 25–30 с. Это не тайм-аут.

```text
zebra pass=1 completed=4096 MiB
zebra pass=1 completed=8192 MiB
...
zebra pass=1 completed=32768 MiB
zebra pass=2 completed=4096 MiB
...
```

**Do not interrupt the first scan with Ctrl+C or press Reset.** Wait for the `.zmap` files and successful service completion. **Не прерывайте первый скан через Ctrl+C и не нажимайте Reset.** Дождитесь сохранения `.zmap` и успешного завершения службы. `32768 MiB` ends one sweep, not the whole job / это конец одного прохода, не всей проверки.

### What happens while you wait / Что происходит во время ожидания

1. **Bring-up.** The driver starts PMU, ACR and MINION and trains available NVLink 2.0 links. On a MISS it has no trusted page map. It processes **1–16 boards sequentially**; the counter starts over for each pass and board.
2. **Destructive scan.** A 32 GiB address space has **8,388,608** physical 4 KiB frames; 16 GiB has **4,194,304**. The driver walks the full range, skips protected WPR regions and quarantines untested pages. It writes and reads patterns across interleaved HBM2 banks and subchannels, then probes suspect lanes and guard sectors. A single faulty lane can affect widely separated addresses. The result is a bitmap, not a contiguous cut in memory size.
3. **Save and qualify.** The service saves each `.zmap` v2 under `/lib/firmware/nvidia-rs/zebra/`. CUDA writes and reads back 64 MiB blocks twice with complementary patterns, leaving a reserve. Only a successful check records the qualified configuration. This is not a sustained full-VRAM stress test.
4. **Reuse.** On a HIT the driver loads the bitmap instead of repeating the sweeps. With all maps cached and the same qualified version, maps and policy, the service also skips CUDA qualification. A missing map, forced calibration or profile change can require extra work. Check `zebra-v100 info` for `CACHED` after restart and `zebra-v100 zmap list` for saved maps.

1. **Инициализация.** Драйвер запускает PMU, ACR и MINION, тренирует доступные линии NVLink 2.0. При MISS проверенного паспорта ещё нет. **От 1 до 16 плат проверяются по очереди**. На каждом проходе и каждой новой плате счётчик начинается заново.
2. **Скан с перезаписью.** В 32 ГиБ **8 388 608** физических фреймов по 4 КиБ, в 16 ГиБ — **4 194 304**. Драйвер проходит весь диапазон, пропускает защищённые области WPR и оставляет непроверенные страницы в карантине. Он записывает и считывает шаблоны с учётом чередования банков и подканалов HBM2, дополнительно проверяет подозрительные полосы и защитные секторы. Один дефект может проявиться по далёким друг от друга адресам. Поэтому результат — битовая карта исключений, а не один отсечённый участок памяти.
3. **Сохранение и проверка.** Служба записывает паспорт `.zmap` v2 каждой карты в `/lib/firmware/nvidia-rs/zebra/`. Затем CUDA дважды записывает и считывает блоки по 64 МиБ с противоположными шаблонами, оставляя резерв. Конфигурация получает отметку о приёмке лишь после успешной сверки. Это не заменяет длительную нагрузку на весь доступный объём VRAM.
4. **Повторный старт.** При HIT драйвер загружает карту исключений вместо глубокого скана. Если все паспорта в кэше, версия, карты исключений и профиль совпадают с проверенными, служба пропускает и проверку CUDA. Потеря паспорта, принудительная калибровка или смена профиля могут увеличить время. После перезапуска проверьте `CACHED` в `zebra-v100 info` и список паспортов `zebra-v100 zmap list`.

**Why times vary.** Capacity and board count set the scan volume. PCIe Gen3 x16 versus x8/x4, chipset lanes, shared PLX switches and SXM2→PCIe adapters affect transfer rates. CPU clock matters for DKMS fat-LTO, not just core count. A retry with `xbar_ndiv` or `no_pmgr` adds another qualification pass. In hybrid mode a desktop holding device handles can defer activation to the next reboot. In this run the installer returned in 147.965 s; calibration ran **after reboot**. The 5.356 s figure measures the service on a later OS boot, not a power cycle or time to login.

**Почему время меняется.** Объём работы зависит от числа плат и ёмкости памяти. На скорость обмена влияют PCIe Gen3 x16 против x8/x4, чипсетные линии, общие коммутаторы PLX и переходники SXM2→PCIe. При сборке DKMS fat-LTO важна и частота CPU, а не только число ядер. Подбор `xbar_ndiv` или `no_pmgr` может добавить повторную проверку. В hybrid графическая оболочка иногда удерживает устройства до перезагрузки. На стенде установщик завершился за 147,965 с, а калибровка началась **после перезагрузки**. 5,356 с — время службы при следующей загрузке ОС, не время до входа и не испытание со снятием питания.

If progress stops, check `systemctl status zebra-v100.service` and `sudo journalctl -b -u zebra-v100.service` before acting. A failed unit, Xid or cooling fault is not normal scan latency. / Если прогресс остановился, проверьте состояние службы и её журнал этими командами. Ошибка службы, Xid или отказ охлаждения — не штатная задержка сканирования.

<a id="community"></a>

## Community Board Registry & Field Testing / Реестр спасённых карт и обратная связь

**0% Telemetry / Offline Runtime.** After installation, Zebra runs locally: no network calls, webhooks or background reporting. Online setup downloads dependencies. Nothing is posted to GitHub unless you submit it yourself.

**Без телеметрии, работа офлайн.** После установки Zebra работает локально: никаких сетевых запросов, вебхуков и фоновой отправки данных. Онлайн-установщик скачивает зависимости. На GitHub попадает только то, что вы отправите сами.

- [Community Board Registry / Реестр спасённых карт](https://github.com/gregorustar-maker/zebra-v100/issues/new?template=board-registry.yml) — Share a redacted `zebra-v100 info` summary and stress-test results, one board per issue. A Board ID or fuse ECID is **optional**. Including it makes a used board searchable by that identifier in [GitHub Issues](https://github.com/gregorustar-maker/zebra-v100/issues). / Опубликуйте очищенную сводку `zebra-v100 info` и результаты стресс-теста: одна плата — одна запись. Серийный номер или ECID указывается **добровольно**. По нему можно будет найти историю подержанной карты в открытом реестре.
- [Field Report or Bug / Полевой отчёт или ошибка](https://github.com/gregorustar-maker/zebra-v100/issues/new?template=bug-report.yml) — Reports of both success and failure help: SXM2 and PCIe revisions, adapters, damaged InfoROM or ECID fallback, one failed NVLink, HBM2 stable only at reduced clocks. Include the workload and duration. / Полезны и удачные, и неудачные испытания: разные ревизии SXM2 и PCIe, переходники, повреждение InfoROM или переход на ECID, отказ одного линка NVLink, стабильность HBM2 лишь на пониженной частоте. Укажите нагрузку и длительность теста.

**Before submitting / Перед отправкой:** remove hostnames, IP addresses, logins, secrets and unintended identifiers from text and screenshots. Never attach raw `.zmap` files or firmware. / Удалите из текста и снимков имена хостов, IP-адреса, логины, секреты и лишние идентификаторы. Не прикладывайте сами файлы `.zmap` и прошивки.

**Experimental / Экспериментально.** ECC is disabled by the packaged load policy. Silent corruption is possible. Verify results against an independent CPU reference. / Политика загрузки отключает ECC. Возможна тихая порча данных. Сверяйте результат с независимым эталоном на CPU.

[License](LICENSE) · [Notices](NOTICE.txt) · [Offline tests](packaging/tests/README.md). Kernel C shim: GPL; third-party notices in `licenses/`. No proprietary driver, VBIOS or GV100 firmware supplied. / Проприетарный драйвер, VBIOS и прошивка GV100 в архив не входят.
