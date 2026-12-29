# Zebra V100 1.1.0 — Clean installation / Чистая установка

[README](../README.md) · [Download / Скачать](../README.md#setup) · [First start / Первый старт](#timings) · [Registry / Реестр](#community) · [Design / Устройство](HOW_IT_WORKS.md)

## 1. Prepare / Подготовка

**EN.** Use a disposable or recoverable Linux x86_64 systemd host, headless GV100s. Temperature and power are safety limits, not guarantees of the driver. Have a console and a known-good kernel. Stop GPU clients, persistence services, VMs and containers using the target cards. Do not detach a display, a VFIO assignment or a card with active DMA. Check PCI resources (`lspci -nnk`, `lspci -vv`), Above 4G Decoding and BAR1. Review IOMMU policy; do not disable VM isolation. Secure Boot needs an enrolled key and locally signed module. Never force-load a mismatched module.

**RU.** Нужен восстановимый стенд Linux x86_64 с systemd, GV100 без мониторов. Драйвер не гарантирует соблюдение лимитов температуры и мощности. Подготовьте консоль и исправное резервное ядро. Остановите клиентов GPU, службы удержания контекста, ВМ и контейнеры, использующие целевые платы. Не отвязывайте дисплей, VFIO или плату с активным DMA. Проверьте PCI (`lspci -nnk`, `lspci -vv`), Above 4G Decoding и BAR1. Не отключайте изоляцию ВМ ради IOMMU. При Secure Boot нужен зарегистрированный ключ и локальная подпись модуля. Не загружайте несовместимый модуль принудительно.

## One-command setup / Автопилот

Run `./install.sh --dry-run` first. Choose `sudo ./install.sh` (prompt), `sudo ./install.sh --yes` (`-y`, required without TTY), or `sudo ./install.sh --offline`. Only use a trusted tree and licensed inputs. **First scan overwrites VRAM.** Stop all GPU clients and have a recovery console. Confirming authorizes the NVIDIA license option and system changes, not just a build.

Сначала выполните `./install.sh --dry-run`. Выберите установку с подтверждением `sudo ./install.sh`, автоматическую `sudo ./install.sh --yes` (`-y`, обязательно без TTY) или `sudo ./install.sh --offline`. Используйте доверенные исходники и лицензионные компоненты. **Первый скан перезаписывает VRAM.** Остановите клиентов GPU, подготовьте консоль восстановления. Подтверждение разрешает изменения системы и опцию принятия лицензии NVIDIA. Политика пакета отключает ECC: возможна тихая порча данных. Сверяйте результат с независимым эталоном на CPU.

**EN.** The packaged policy disables ECC. Silent corruption is possible; check results against an independent CPU reference.

1. Review the OS, kernel, GV100 inventory, dedicated/hybrid mode, DRM/display manager, nouveau, NVIDIA versions, dependencies, Rust and local inputs. A dry run shows the plan even with missing dependencies; it does not test the boards.
2. Online setup uses apt (Ubuntu/Debian/Proxmox), dnf (Fedora/RHEL/Rocky/Alma) or pacman (Arch). Enable repositories with matching kernel headers and DKMS. If Rust ≥1.100 with `x86_64-unknown-none` is missing, the installer uses `https://sh.rustup.rs` to provision minimal Rust 1.100.0 under `/var/lib/zebra-v100/toolchain`. DKMS retains its PATH; your shell profile stays unchanged.
3. If `NVIDIA-Linux-x86_64-580.178.04.run` is absent beside the script and in the cache, setup downloads it from `us.download.nvidia.com` to `/var/cache/zebra-v100/`. It checks SHA-256 of `kernel/nvidia/nv-kernel.o_binary` and extracts or checks `gv100.fw`. **This does not authenticate the entire executable.** Verify its origin separately.
4. In hybrid mode preinstall the matching stock stack. If the desktop holds devices, setup enables the service but defers activation until reboot. In dedicated mode replacing an incompatible stack can stop the GUI and requires separate consent. See `/var/log/zebra-v100-install.log`.
5. Setup checks BAR1 and IOMMU, builds the module via DKMS and enables the service. Unless deferred, it starts immediately. `sudo ./packaging/verify-clean-install.sh --cycle` restarts it. `sudo ./uninstall.sh --purge-toolchain` also removes the isolated Rust installation. Only an unchanged Zebra-created blacklist is removed; OS packages and NVIDIA stay installed.

**RU.**

1. До изменений установщик показывает ОС, ядро, GV100 и режим dedicated/hybrid, DRM и display-manager, nouveau, версии NVIDIA, зависимости, Rust и локальные файлы. `--dry-run` показывает план даже при нехватке компонентов; это не проверка работоспособности GPU.
2. Онлайн apt (Ubuntu/Debian/Proxmox), dnf (Fedora/RHEL/Rocky/Alma) или pacman (Arch) ставит недостающие headers, DKMS, GCC или Clang/LLVM, make, binutils, libelf, Python, kmod, udev, zstd, curl, tar и psmisc. Нужны рабочие репозитории ОС с DKMS. При отсутствии Rust ≥1.100 с `x86_64-unknown-none` загружается https://sh.rustup.rs и ставится минимальный Rust 1.100.0 в `/var/lib/zebra-v100/toolchain`; DKMS сохраняет PATH. Пользовательский профиль не меняется.
3. Если `NVIDIA-Linux-x86_64-580.178.04.run` отсутствует рядом со скриптом и в кеше, установщик скачивает его с us.download.nvidia.com в `/var/cache/zebra-v100/`. Проверяется SHA-256 объекта `kernel/nvidia/nv-kernel.o_binary`, извлекается или проверяется `gv100.fw`. **Хеш объекта не удостоверяет весь запускаемый .run** — проверяйте происхождение локального файла отдельно.
4. В hybrid заранее установите совместимый стек NVIDIA: Zebra не заменяет его. Если заняты дескрипторы рабочего стола, установка включает службу, но откладывает запуск до перезагрузки. Первый вход может ждать калибровку несколько минут на карту. В dedicated замена несовместимого стека может остановить GUI, для этого нужно отдельное согласие. Лог: `/var/log/zebra-v100-install.log`.
5. Проверяются BAR1 и IOMMU, собирается модуль Zebra через DKMS, включается systemd-служба и, если запуск не отложен, сразу стартует. Проверка: `sudo ./packaging/verify-clean-install.sh --cycle` перезапускает службу. `sudo ./uninstall.sh --purge-toolchain` удаляет также изолированный Rust. Удаляется только созданный Zebra неизменённый blacklist; системные пакеты и NVIDIA остаются.

**Offline.** `sudo ./install.sh --offline` neither downloads nor replaces the driver. Provision dependencies, Rust with the target above, `nvidia-smi`, `libcuda.so.580.178.04` and the matching stock module in hybrid mode. Unload nouveau. Put the trusted `.run` or `gv100.fw` beside the script or the firmware in `/lib/firmware/nvidia-rs/580.178.04/`. Preview with `./install.sh --offline --dry-run`.

**Без сети:** `sudo ./install.sh --offline` не скачивает и не заменяет драйвер. Заранее установите зависимости, Rust с целью, `nvidia-smi`, `libcuda.so.580.178.04` и в hybrid штатный модуль этой версии. Выгрузите nouveau. Подготовьте локальный `.run` или `gv100.fw` рядом со скриптом либо прошивку в `/lib/firmware/nvidia-rs/580.178.04/`. Для предварительной проверки: `./install.sh --offline --dry-run`.

Optional offline preparation examples; add curl, tar and DKMS. / Примеры подготовки офлайн; добавьте curl, tar и DKMS.

```sh
# Debian / Ubuntu
sudo apt-get install build-essential linux-headers-$(uname -r) libelf-dev python3 dkms kmod psmisc udev zstd pciutils
# Fedora / RHEL (enable DKMS repository)
sudo dnf install gcc make binutils kernel-devel-$(uname -r) elfutils-libelf-devel python3 kmod psmisc systemd-udev zstd pciutils
# Arch (linux-lts-headers for LTS / для LTS)
sudo pacman -S --needed base-devel linux-headers python dkms kmod psmisc zstd pciutils
# Proxmox VE host, no PCI passthrough of these GPUs / хост без проброса этих GPU
sudo apt-get install build-essential proxmox-headers-$(uname -r) libelf-dev python3 dkms kmod psmisc udev zstd pciutils
```

**EN.** Require Python ≥3.9, Bash, GNU binutils, Rust 1.100.0 and Cargo visible to **root and DKMS**, not just your login shell. Install clang/LLVM/lld for a Clang kernel. If using a trusted root rustup installation, provision once before offline installation:

**RU.** Нужны Python ≥3.9, Bash, GNU binutils, Rust 1.100.0 и Cargo, доступные **root и DKMS**, а не только обычному пользователю. Для ядра Clang установите clang/LLVM/lld. При доверенной установке rustup для root заранее подготовьте инструменты:

```sh
sudo -H /root/.cargo/bin/rustup toolchain install 1.100.0 --profile minimal --target x86_64-unknown-none
sudo -H /root/.cargo/bin/rustc +1.100.0 --target x86_64-unknown-none --print target-libdir
```

## 2. First boot policy / Политика первого запуска

**EN.** Check the archive against the distributor's trusted SHA-256. Extract to a trusted directory not writable by others. If an earlier package is installed, stop clients, save maps and profiles privately, uninstall using **that version's** script, then verify no foreign `nvidia_rs` remains. `install.sh` normally starts the service immediately unless hybrid activation is deferred. If a board already needs a known cap, configure it **before** installation with the bundled CLI. Use the actual OBD from trusted inventory, not a PCI address. The ID below is synthetic. Skip this section on uncharacterized hardware; isolate suspect boards first.

**RU.** Сверьте SHA-256 с доверенной контрольной суммой поставщика. Распакуйте в защищённый каталог. Для обновления остановите клиентов, отдельно сохраните паспорта и профили, удалите старый пакет **его** скриптом и убедитесь в отсутствии чужого `nvidia_rs`. `install.sh` обычно сразу запускает службу, кроме отложенного старта в hybrid. Если плате уже нужен известный потолок, задайте его **до** установки через комплектный CLI. Используйте OBD из проверенной описи, а не адрес PCI. Номер ниже синтетический. Не подбирайте параметры вслепую: сначала изолируйте подозрительные платы.

```sh
tar xzf zebra-v100-1.1.0-linux-x86_64.tar.gz
cd zebra-v100-1.1.0
./packaging/verify-clean-install.sh --dry-run
# First install needs no profile. / Для чистой установки профиль не нужен.
```

## 3. Install and verify / Установка и приёмка

**EN.** Choose **one** route. First boot writes VRAM outside WPR and may take minutes per card. Stay at the console. The installer builds DKMS or installs directly for this kernel only, enables a systemd oneshot and saves passports. Neither route tests all CUDA workloads.

**RU.** Выберите **один** путь. Первый запуск перезаписывает VRAM вне WPR и может занять минуты на карту. Наблюдайте за консолью. Установщик собирает DKMS или устанавливает только для текущего ядра, включает службу systemd и сохраняет паспорта. Это не испытание всех нагрузок CUDA.

```sh
# A: fresh machine, no maps, no installation / чистый стенд без паспортов и установки
sudo ./packaging/verify-clean-install.sh --install-and-cycle > receipt.json
```

```sh
# B: staged installation or restored maps / поэтапно или с восстановленными паспортами
sudo ./install.sh
zebra-v100 status
zebra-v100 smi -L
zebra-v100 zmap list
sudo ./packaging/verify-clean-install.sh --cycle > receipt.json
```

**EN.** `--dry-run` exercises only the read-only paths (`ok:true`, `ready:false`); it cannot validate kernel headers or hardware. Both live modes require root and a free cluster. They verify the firmware, installed parameters, service, SMI PCI set and sysfs maps, then stop the service (`down`), require fresh zero ACR and GR unload notes per BDF before `up`, and require the same serials and `CACHED` after restart. Stock NVIDIA neighbours must stay on `nvidia`. The kernel journal must be readable, retain the interval and show no new Xid. Exit 0 and `ready:true` mean this cycle passed, not that memory is reliable. Route B covers only the verifier interval; inspect the installation logs separately.

**RU.** `--dry-run` выполняет только чтение (`ok:true`, `ready:false`), не подтверждает заголовки ядра и исправность оборудования. Оба живых режима требуют root и свободного кластера. Проверяются прошивка, параметры модуля, служба, набор адресов SMI и паспорта sysfs. Затем служба останавливается (`down`); до `up` нужны свежие нулевые статусы выгрузки ACR и GR по каждому BDF. После старта требуются те же OBD и `CACHED`. Соседние NVIDIA должны оставаться на `nvidia`. Журнал ядра должен хранить весь интервал без новых Xid. Код 0 и `ready:true` подтверждают этот цикл, но не надёжность памяти. Вариант B охватывает только интервал приёмки, отдельно прочтите журнал установки.

<a id="timings"></a>

## First-Run Timings: Why Initial Calibration Takes Minutes (Not a Hang!) & Sub-Second Cached Boots / Тайминги первого запуска: почему первичная калибровка идёт долго (это не зависание!) и мгновенный старт со второго раза

**EN.** `zebra-v100.service` is a systemd oneshot. The installer waits for it, but the driver reports progress to the **kernel journal**, not the installer terminal. A quiet terminal is normal while the counters advance. On four 32 GiB cards, allow about **35 minutes for the first service start**. A cache hit takes a fraction of a second **per card**, not for the whole OS.

**RU.** `zebra-v100.service` — служба systemd типа oneshot. Установщик ждёт её завершения, а драйвер пишет ход проверки **в журнал ядра**, а не в окно установки. Если счётчики растут, тишина в первом окне нормальна. На четырёх платах по 32 ГиБ отведите **около 35 минут на первый старт службы**. Доли секунды при попадании в кэш относятся **к одной карте**, а не к загрузке ОС.

| Stage / Этап | Typical budget / Ориентир | 1.1.0 lab / Стенд 1.1.0 |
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

## Zebra V100 Inspector

Online setup installs Tk if missing (Fedora: python3-tkinter). Start `zebra-v100 gui` as the desktop user. Without Tk or a display use `zebra-v100 info [--json]` and `zebra-v100 doctor [--json]`. / Онлайн-установщик ставит Tk, если он отсутствует. В обычной сессии запустите `zebra-v100 gui`. Без дисплея или Tk доступны `zebra-v100 info [--json]` и `zebra-v100 doctor [--json]`. [Возможности и ограничения](RESCUE_CAPABILITIES.md).

## 4. Operations / Эксплуатация

`/etc/zebra-v100/profiles.conf`: root only, one OBD per line, up to 16. `set` replaces the whole row. A profile is policy, not a passport. Changes apply on the next module load, never live. / Только root, одна строка на OBD, до 16 строк. `set` заменяет строку целиком. Профиль не заменяет паспорт. Изменения вступают в силу при следующей загрузке модуля.

```sh
# Examples, not a sequence / Примеры, не последовательность действий
sudo zebra-v100 profile list
sudo zebra-v100 profile set 0320000000001 xbar_ndiv=74
# Only with independent supply monitoring / Только при внешнем контроле питания
sudo zebra-v100 profile set 0320000000001 no_pmgr=1 xbar_ndiv=74
sudo zebra-v100 profile clear 0320000000001
# Idle group only / Только для свободной группы
sudo systemctl restart zebra-v100.service
zebra-v100 smi topo -m
zebra-v100 run -- ./my-cuda-app
```

**EN.** `no_pmgr=1` alone is also valid. It can remove power readings and closed-loop input protection. Do not remove a required ceiling on a marginal board. Back up `/lib/firmware/nvidia-rs/zebra/` before `sudo zebra-v100 calibrate --serial SERIAL` or `--all`; both recycle the group. Validate a map with `zebra-v100 zmap verify FILE --serial SERIAL`. Test simultaneous allocations, peer copies and CPU checksums at sustained temperature before trusting results. Keep raw maps and logs private. Redact serials unless intentionally volunteering one for the public registry.

**RU.** Допустим и отдельный `no_pmgr=1`. Могут пропасть измерение мощности и контроль входа по обратной связи. Не снимайте необходимый потолок с нестабильной платы. До `sudo zebra-v100 calibrate --serial SERIAL` или `--all` скопируйте `/lib/firmware/nvidia-rs/zebra/`: обе команды перезапускают группу. Проверка файла — `zebra-v100 zmap verify FILE --serial SERIAL`. Проверьте одновременные аллокации, межкарточные копии и контрольные суммы на CPU при длительном прогреве. Не публикуйте файлы паспортов и полные журналы. Удалите OBD, если не решили добровольно указать его в реестре.

## 5. Stop on failure / Остановка при ошибке

```sh
sudo journalctl -b -u zebra-v100.service
sudo journalctl -k -b
sudo modinfo -p nvidia_rs
sudo ./uninstall.sh --dry-run
# Normal teardown only / Только штатная остановка
sudo ./uninstall.sh
```

**EN.** ACR nonzero or missing, Xid, mismatches, cooling failure or unexplained power loss: stop workloads. Do not force unload, reset PCI, retry binding or assume a second scan repairs hardware. Preserve evidence and arrange controlled maintenance. On normal removal, maps are backed up under `/var/backups/zebra-v100/` unless `--purge-maps` is explicitly used. Profiles remain in `/etc`; review them before reinstalling.

**RU.** При ненулевом или отсутствующем ACR, Xid, расхождении данных, отказе охлаждения или необъяснимом пропадании питания остановите нагрузки. Не форсируйте выгрузку, сброс PCI и повторную привязку. Сканирование не ремонтирует железо. Сохраните данные для диагностики и запланируйте обслуживание. При штатном удалении паспорта копируются в `/var/backups/zebra-v100/`, если явно не указан `--purge-maps`. Профили остаются в `/etc`; перед повторной установкой проверьте их.

<a id="community"></a>

## Community Board Registry & Field Testing / Реестр спасённых карт и обратная связь

**0% Telemetry / Offline Runtime.** After installation, Zebra runs locally: no network calls, webhooks or background reporting. Online setup downloads dependencies. Nothing is posted to GitHub unless you submit it yourself.

**Без телеметрии, работа офлайн.** После установки Zebra работает локально: никаких сетевых запросов, вебхуков и фоновой отправки данных. Онлайн-установщик скачивает зависимости. На GitHub попадает только то, что вы отправите сами.

- [Community Board Registry / Реестр спасённых карт](https://github.com/gregorustar-maker/zebra-v100/issues/new?template=board-registry.yml) — Share a redacted `zebra-v100 info` summary and stress-test results, one board per issue. A Board ID or fuse ECID is **optional**. Including it makes a used board searchable by that identifier in [GitHub Issues](https://github.com/gregorustar-maker/zebra-v100/issues). / Опубликуйте очищенную сводку `zebra-v100 info` и результаты стресс-теста: одна плата — одна запись. Серийный номер или ECID указывается **добровольно**. По нему можно будет найти историю подержанной карты в открытом реестре.
- [Field Report or Bug / Полевой отчёт или ошибка](https://github.com/gregorustar-maker/zebra-v100/issues/new?template=bug-report.yml) — Reports of both success and failure help: SXM2 and PCIe revisions, adapters, damaged InfoROM or ECID fallback, one failed NVLink, HBM2 stable only at reduced clocks. Include the workload and duration. / Полезны и удачные, и неудачные испытания: разные ревизии SXM2 и PCIe, переходники, повреждение InfoROM или переход на ECID, отказ одного линка NVLink, стабильность HBM2 лишь на пониженной частоте. Укажите нагрузку и длительность теста.

**Before submitting / Перед отправкой:** remove hostnames, IP addresses, logins, secrets and unintended identifiers from text and screenshots. Never attach raw `.zmap` files or firmware. / Удалите из текста и снимков имена хостов, IP-адреса, логины, секреты и лишние идентификаторы. Не прикладывайте сами файлы `.zmap` и прошивки.
