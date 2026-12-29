# Zebra V100 rescue matrix / Матрица восстановления Zebra V100

[English](#english) · [Русский](#русский) · [Installation / Установка](CLEAN_INSTALL_GUIDE.md) · [Design / Устройство](HOW_IT_WORKS.md) · [README](../README.md)

## English

Zebra can **stop allocating known bad memory**. It cannot make a damaged cell reliable. Start with a headless, enumerated GV100 and a recovery console. `RmInitAdapter failed`, MODS codes, Xids and wrong CUDA results are symptoms, not component diagnoses.

**Scope.** Experimental Linux x86-64, 16/32 GiB GV100, matching 580.178.04 userspace. **Base** describes the packaged 1.1.0 path or the accompanying tools. **Conditional** needs specific hardware, configuration or a driver revision with that feature; check the actual module and probe logs. The new CLI alone does not add kernel features. The four-board measurements in the README do not qualify every SKU, fault or clock.

### What can still work?

| Symptom | Mechanism and scope | What to verify |
|---|---|---|
| Repeating HBM2 stripes; 64-entry InfoROM page blacklist (PBL) full | **Base.** Bypass the capacity limit, not the known exclusions. The allocator consults **1 bit / 4 KiB PFN** (512 KiB or 1 MiB per board). Sector companion and ECC band guards can exclude additional suspect pages. Live PBL and protected WPR exclusions are separate from raw observations. | An exclusion is not necessarily a measured failure. No InfoROM flash. `HEALTHY` is a sample, not a full memory test. |
| Plenty of free bytes but few contiguous runs | **Zebra placement.** Virtual GR context chunking uses clean 64 KiB pieces where supported. Bypass 2 MiB huge-page placement and compression-tag (comptag) storage on affected paths rather than crossing bad PFNs. | Physical alignment and some contiguous boot reservations remain mandatory. A board can still fail to start. |
| Faults between scans | `zmap merge` validates and unions two maps. `v100_zebra_quarantine_test_pfn` exercises retirement on each applicable Zebra RM heap under the node lock (UINT_MAX = off). | No automatic on-disk union, migration or PFN inference from virtual addresses or ECC counts. The separate LiveEngine pool retains its startup map. |
| Missing OBD or damaged PBL | OBD takes precedence. Stable fuse ECID supplies a fallback key. On cache MISS either fallback identity or unreadable PBL forces two sweeps and sector probes. | A HIT is read-only; a failed PBL cannot supplement the cached bitmap. ECID does not supply VBIOS or power tables. |
| Missing INA3221, PMGR initialization failure, PMU Halt / Xid 62 | **Conditional.** On eligible boot-rail configurations a per-board `no_pmgr=1` profile permits omission of optional PMGR. This is open-loop, not simulated telemetry. A 1 Hz on-die thermal guard can reduce performance when temperature rises. | Xid 62 does not identify a failed shunt monitor. Do not opt out merely because a working sensor disappeared. See electrical limits below. |
| Repeatable compute errors despite a stable map | **Base.** Select an independent fabric ceiling by domain mask: XBAR=1, NVD=2, SYS=4. The CLI `xbar_ndiv=74` requests about 555 MHz for XBAR only, without imposing that ceiling on GPC/Tensor Cores. | The selected domains share a ceiling. Lower thermal/rail limits still win. Measure correctness **and** throughput; sensitivity does not locate the failing part. |
| Marginal HBM2 timing | Automatic NDIV ladder 82→78→74→70→67→65. `v100_hbm_underclock_rescue=1` permits 62→60→56→52 (702 MHz). | DBE requests PFIFO quiescence. Busy engines or lock failure can defer the transition. |
| NVLink 2.0 training failure | `v100_nvlink_disable_mask` bits 0–5 exclude ports before training. Only mutually confirmed ACTIVE endpoints are routed. | Bandwidth and reachability depend on surviving pairs. |
| Modern RTX 30/40/50 display beside Volta | **Base hybrid mode.** NVIDIA open kernel modules (`nvidia-open`) do not support Volta. The matching stock stack keeps the RTX; Zebra binds eligible headless GV100s. `zebra-v100 run -- COMMAND` gives the process a separate mount namespace. | Check stock version and seat ownership. Not a security sandbox, a merged CUDA pool or direct cross-driver CUDA P2P. |
| PCIe-only peers or VFIO passthrough | **Conditional.** Driver-side PCIe/BAR1 P2P gating is relaxed. Whole-device passthrough needs suitable IOMMU groups and sufficient guest 64-bit MMIO. | Capability bits do not create a route. Check bridge windows, ACS, peer copies in both directions and guest BARs. Do not defeat isolation or bind the same function on host and guest. |
| Healthy silicon, bandwidth experiment | **Optional, not a rescue step.** V100S-class 1107 MHz HBM2 unlock: 4096 bits × 2 × 1107 MHz / 8 ≈ 1.13 TB/s theoretical (>1 TB/s), not measured application bandwidth. | Above specification for ordinary V100s. Higher clocks can silently corrupt results. Never combine this experiment with initial recovery. |

**Power:** open-loop does **not** enforce 300 W. A 1 Hz temperature sample cannot bound transient current or VRM temperature.

### First inspection — no installation required

```sh
python3 -I packaging/zebra_doctor.py
zebra-v100 doctor --json
zebra-v100 doctor --sysroot ./snapshot --json
```

Use the first command from the source tree or the others with the installed CLI. No sudo required. No driver loading, `nvidia-smi`, PCI writes, ROM reads or stress test. The tool reads sysfs/procfs and local prerequisites (kernel build tree, DKMS path, udev rule and seat data). A trusted snapshot mirrors those paths under one directory; preserve relative PCI symlinks. `status` is the worst of `checks[]` (`check`, `bdf`, `status`, `message`). Exit 0 = PASS or WARN, 1 = FAIL, 2 = usage error. Missing evidence is not a clean bill of health. Review DMI and topology before publishing JSON.

1. **BAR0/BAR1.** A zero start or disabled resource is a blocker. A 256 MiB window is not 256 MiB of VRAM. Full BAR1 requires 64-bit MMIO and sufficient upstream windows.
2. **PCIe.** Current/max link data covers PLX/Broadcom PEX switches. Gen1 at idle and a wired x8 slot can be normal. Restricted extended config means ACS is unknown, not disabled.
3. **Isolation and boot.** IOMMU groups alone do not prove DMA translation. `iommu.strict` controls invalidation. `iommu=pt` or `iommu.passthrough=1` changes the default domain and can weaken protection; do not casually change VM hosts. Sign modules for Secure Boot. Resolve nouveau and GDM/Mutter `seat0` ownership before binding.
4. **Cooling.** Doctor's conservative warning/stop thresholds are 80/90 °C or lower reported hwmon limits, not firmware trip points. No exported Zebra key before binding is normal; doctor cannot inspect InfoROM integrity.

### Keep evidence, not just the latest scan

```sh
zebra-v100 zmap merge before.zmap after.zmap union.zmap
zebra-v100 zmap verify union.zmap
```

Work on trusted backups. Both v1 (32 GiB) and v2 inputs must validate and agree on identity and geometry. Bitwise OR never clears an exclusion. The tool recomputes `raw_bad_pfns` and IEEE CRC32 over the bitmap, publishes a **new** v2 file (0600, same-directory hard link, no overwrite) and does not install it or change live allocations. CRC is not authentication. Verify against the physical board before deployment. Back up before any calibration: **scans overwrite VRAM**. The packaged policy disables ECC. Compare known inputs against independent CPU results after warm-up, restart and sustained load.

### What Zebra Cannot Fix in Software

A shorted VRM, a blown fuse or broken PCIe connection is outside software recovery. PCI enumeration and accessible BAR0 are prerequisites.

## Русский

Zebra может **исключить известные дефектные страницы из распределения памяти**, но не вернуть надёжность повреждённой ячейке. Нужны видимая на PCIe карта GV100 без монитора и резервная консоль. `RmInitAdapter failed`, коды MODS, Xid и неверные результаты CUDA — симптомы, а не указание на конкретную неисправную деталь.

**Границы применимости.** Экспериментальный драйвер для Linux x86-64, GV100 на 16/32 ГиБ и userspace 580.178.04. **База** — путь пакета 1.1.0 или сопутствующие утилиты. **При условиях** — нужны подходящее оборудование, настройка или версия драйвера с соответствующим механизмом. Сверяйте модуль и журнал инициализации. Обновление CLI не добавляет функций ядра. Измерения на четырёх платах в README не подтверждают все модели, режимы и виды дефектов.

### Что удаётся сохранить?

| Симптом | Механизм и условия | Что проверить |
|---|---|---|
| Полосатый дефект HBM2, заполнена InfoROM PBL на 64 записи | **База.** Обходим предел числа записей, а не известные запреты. Аллокатор использует **1 бит на физическую страницу PFN размером 4 КиБ** (512 КиБ или 1 МиБ на карту). Защитные маски для связанных секторов и полос ECC могут исключать дополнительные страницы. Текущие PBL и защищённые области WPR учитываются отдельно от сырых наблюдений. | Не каждое исключение означает измеренную ошибку. InfoROM не прошивается. `HEALTHY` означает проверку выборки, а не всей памяти. |
| Свободных байтов много, непрерывных участков мало | **Размещение Zebra.** Там, где это поддерживается, виртуальный контекст GR собирается из исправных фрагментов по 64 КиБ. На затронутых путях обходятся большие страницы по 2 МиБ и хранилище тегов сжатия (comptag), чтобы не пересекать плохие PFN. | Выравнивание и часть непрерывных резервов при старте обязательны. Инициализация всё ещё может не пройти. |
| Изменение карты дефектов | `zmap merge` проверяет и объединяет два паспорта. `v100_zebra_quarantine_test_pfn` исключает тестовый PFN под блокировкой RM на каждой подходящей карте (UINT_MAX = выкл.). | Нет автоматического объединения на диске, миграции или вычисления PFN из VA либо счётчика ECC. Пул LiveEngine использует исходную карту. |
| Отказ OBD или PBL | Приоритет OBD, резервный ключ — стабильный ECID. При MISS резервный ключ или отказ PBL вызывает два прохода и секторные пробы. | HIT не записывает VRAM. Недоступная PBL не дополняет паспорт. ECID не заменяет VBIOS и таблицы питания. |
| Нет INA3221, отказ PMGR, PMU Halt / Xid 62 | **При условиях.** Для подходящей конфигурации с исходным питанием (boot rail) профиль `no_pmgr=1` разрешает пропустить необязательный PMGR на конкретной плате. Это разомкнутый контур, а не имитация телеметрии. Термозащита по датчику кристалла с частотой 1 Гц может снизить производительность при нагреве. | Xid 62 не доказывает отказ измерителя тока. Исчезновение ранее работавшего датчика — не основание отключать контроль. См. ограничения питания ниже. |
| Воспроизводимые ошибки вычислений при стабильной карте дефектов | **База.** Отдельный предел частоты внутренних шин по маске: XBAR=1, NVD=2, SYS=4. В CLI `xbar_ndiv=74` запрашивает около 555 МГц только для XBAR, не ограничивая этим значением GPC и Tensor Cores. | У выбранных доменов общий потолок. Более строгие пределы по питанию и нагреву сохраняются. Измеряйте точность и скорость; чувствительность к частоте не локализует дефект. |
| Нестабильная HBM2 | Ступени NDIV 82→78→74→70→67→65. `v100_hbm_underclock_rescue=1` разрешает 62→60→56→52 (702 МГц). | DBE вызывает запрос остановки PFIFO. Занятые движки или блокировки могут отложить переход. |
| Отказ обучения NVLink 2.0 | Биты 0–5 `v100_nvlink_disable_mask` исключают порты до обучения. Для маршрута требуется взаимное подтверждение ACTIVE. | Скорость и связность зависят от оставшихся пар. |
| Современная RTX 30/40/50 для вывода рядом с Volta | **База, hybrid.** Открытые модули NVIDIA (`nvidia-open`) не поддерживают Volta. Совместимый штатный стек сохраняет RTX; Zebra получает подходящие GV100 без мониторов. `zebra-v100 run -- COMMAND` запускает процесс в отдельном пространстве монтирования. | Проверьте версии и принадлежность графической сессии. Это не защитная песочница, не общий пул CUDA и не прямой CUDA P2P между драйверами. |
| Передача через PCIe или проброс VFIO | **При условиях.** Сняты программные ограничения PCIe/BAR1 P2P. Для проброса целого устройства нужны подходящие группы IOMMU и достаточное окно 64-битного MMIO в гостевой системе. | Флаги возможностей не создают маршрут. Проверьте окна мостов, ACS, копирование в обе стороны и BAR в госте. Не ослабляйте изоляцию и не отдавайте одну функцию одновременно хосту и гостю. |
| Исправный кристалл, эксперимент с пропускной способностью | **Опция, не этап восстановления.** Разблокировка HBM2 уровня V100S на 1107 МГц: 4096 бит × 2 × 1107 МГц / 8 ≈ 1,13 ТБ/с теоретически (>1 ТБ/с), а не измеренная скорость приложения. | Для обычной V100 частота превышает спецификацию. Возможна тихая порча данных. Не совмещайте эксперимент с начальной диагностикой. |

**Питание:** разомкнутый контур **не гарантирует лимит 300 Вт**. Измерение температуры кристалла раз в секунду не ограничивает броски тока и не определяет нагрев VRM.

### Первичный осмотр без установки

```sh
python3 -I packaging/zebra_doctor.py
zebra-v100 doctor --json
zebra-v100 doctor --sysroot ./snapshot --json
```

Первая команда выполняется из дерева исходников, остальные — установленной утилитой. Sudo не требуется. Нет загрузки драйверов, вызовов `nvidia-smi`, записи в PCI, чтения содержимого ROM или стресс-теста. Проверяются sysfs/procfs и локальные предпосылки установки (дерево сборки ядра, путь DKMS, правило udev и данные seat). В доверенном снимке сохраните структуру путей и относительные ссылки PCI. `status` — худший результат из `checks[]` (`check`, `bdf`, `status`, `message`). Код выхода 0 — PASS или WARN, 1 — FAIL, 2 — ошибка аргументов. Недостаток данных не подтверждает исправность. Перед публикацией JSON просмотрите DMI и топологию.

1. **BAR0/BAR1.** Нулевой адрес или отключённый ресурс блокируют работу. Полное окно BAR1 требует 64-битного MMIO и достаточных окон мостов.
2. **PCIe.** Доступны текущая и максимальная скорость и ширина, включая PLX/Broadcom PEX. Gen1 в простое и x8 могут быть нормой. Без расширенной конфигурации состояние ACS неизвестно.
3. **Изоляция и загрузка.** Наличие групп IOMMU не доказывает трансляцию DMA. `iommu.strict` управляет инвалидацией. `iommu=pt` и `iommu.passthrough=1` меняют домен по умолчанию и могут ослабить защиту; не меняйте политику хоста ВМ без анализа. При Secure Boot подпишите модули. До привязки исключите конфликт с nouveau и GDM/Mutter на `seat0`.
4. **Охлаждение.** Пороги предупреждения и остановки в doctor — 80/90 °C либо меньшие пределы hwmon, а не точки срабатывания прошивки. До привязки отсутствие ключа Zebra нормально; doctor не проверяет целостность InfoROM.

### Сохраняйте историю, а не только последний скан

```sh
zebra-v100 zmap merge before.zmap after.zmap union.zmap
zebra-v100 zmap verify union.zmap
```

Работайте с доверенными резервными копиями. Оба паспорта v1 (32 ГиБ) или v2 должны пройти проверку и совпасть по идентификатору и геометрии. Побитовое ИЛИ не снимает исключений. Утилита пересчитывает `raw_bad_pfns` и IEEE CRC32 по битовой карте и публикует **новый** файл v2 (0600, жёсткая ссылка в том же каталоге, без замены). Паспорт не устанавливается, действующие выделения не меняются. CRC не удостоверяет происхождение. Перед применением сверьте карту с физической платой. Сохраните резервную копию до калибровки: **скан перезаписывает VRAM**. Политика пакета отключает ECC. Сравнивайте результат с независимым эталоном на CPU после прогрева, перезапуска и длительной нагрузки.

### Что Zebra не исправит программно

Замыкание VRM, отказ предохранителя и обрыв PCIe находятся вне области программного восстановления. Требуются видимость на PCI и доступный BAR0.
