# Zebra V100 1.1.0 — How it works / Как это работает

## First use / Первый запуск

On a cache miss the PCI scan precedes PMGR and boost. The CLI then opens each RM node and checks CUDA PCI identities and two full readbacks of 64 MiB blocks (256 MiB reserve). A board-specific calibration I/O error, first-open I/O failure or data mismatch permits one fresh module load with XBAR capped at 74 and, only on SXM2, optional PMGR omission. This is not a hot switch. Existing overrides are never silently replaced. Generic CUDA, infrastructure and unattributed failures stop the transaction. Open-loop power requires independent monitoring. Good boards stay at stock settings. The qualification receipt binds the version, profiles and map digests. A fresh scan or policy change invalidates the fast path.

Сначала проверяются штатные параметры. Ошибка конкретной платы допускает один повтор с ограничением XBAR, для SXM2 также запрашивается пропуск PMGR. Результат сохраняется только после CUDA-проверки; без измерения мощности нужен внешний контроль. `profile list` показывает и штатный режим. В hybrid `systemctl stop zebra-v100` выгружает модуль, сохраняя изоляцию GV100 от рабочего стола. Чтобы вернуть исходные привязки, затем выполните `sudo zebra-v100 down` или штатное удаление. Если рабочий стол уже держит карты при установке, перезагрузитесь: первый запуск службы предшествует GDM и может занять десятки минут.

[README](../README.md) · [Install / Установка](CLEAN_INSTALL_GUIDE.md)

## English

### From address stripes to a physical exclusion set

A CUDA address is not a row on an HBM stack. Interleaving can turn a local electrical defect into periodic errors across the framebuffer. Reserving the top few GiB does not fix that. Zebra uses one bit per physical 4 KiB page frame (PFN), before allocation. The bitmap costs 512 KiB at 16 GiB or 1 MiB at 32 GiB. It can describe millions of exclusions without adding a list walk for every individual PFN.

1. `packaging/bin/zebra-v100` discovers 1–16 eligible PCI functions, rejects unsafe owners and checks clients. `up` records original drivers, selects explicit BDFs and passes load parameters. BDF is a routing address, **not** persistent board identity. The kernel checks silicon, SKU, memory geometry and InfoROM; duplicate keys are refused. A stable ECID replaces an unreadable OBD. ECID or PBL failure forces deep calibration on MISS.
2. `kernel-open/nvidia/v100_zebra.h` reads `nvidia-rs/zebra/zebra-<key>.zmap` through the firmware loader. A valid hit skips pattern writes. A miss can destroy prior VRAM contents. With valid OBD, readable empty PBL and no protected WPR range, the fast path samples the upper 64 MiB plus distributed windows: 80/96 MiB in total. `HEALTHY` means a clean sample, not exhaustive coverage.
3. A forced calibration, defects or ineligible fast path lead to deeper testing: complementary patterns, global passes and sector probes for repeatable stripes. The method is sampled; even a deep scan is not an exhaustive cell test. WPR is protected, not recycled as known-good memory. Live PBL and reserved ranges are overlaid separately from the saved raw bitmap.
4. `src/nvidia/src/mmu/zebra.rs` and `placement.rs` constrain physical placement; `rmapi/memory.rs` keeps maps separate for sparse GPU IDs. RM and UVM must receive usable backing pages. Aligned runs still matter: many scattered good frames cannot replace a required contiguous boot allocation. A probe may legitimately fail with plenty of nominal free bytes.

`status` reports `(total_pfns − excluded_pfns) / 262144` GiB before RM overhead. `smi` reports application-visible memory after reservations. Neither establishes the largest allocation, unified capacity, ECC coverage or future reliability.

### Passport format and trust boundary

`zebra_format.h` and CLI `verify()` check the 64-byte little-endian header. Offsets: 0 magic `NVRSZMP7`, 8 version 2, 12 zero flags, 16 zero-padded 24-byte OBD field, 40 raw population, 44 IEEE CRC32 over bitmap, 48 total PFNs, 52 twelve zero bytes. Bitmap at 64, least significant bit first, 1 = unavailable. Legacy `NVRSZMP6` v1 implies 32 GiB and requires zeros from 48 to 63. Length, serial, geometry, reserved bytes, CRC and population must agree.

CRC is not authentication. Keep the firmware directory root-controlled. The CLI validates the sysfs export and saves through a temporary file, fsync and rename. Back up before rescanning: a new scan is not automatically unioned with historical evidence. On the reference GPU 2, the lab retained the **union** of two observations. Its final passport and clock policy are not bundled. Never copy a passport to another OBD.

### Two different failure modes

- **Clock sensitivity:** `v100_zebra_fabric_sn`, `v100_zebra_fabric_ndiv` and `v100_zebra_fabric_mask` are parallel comma-separated arrays. Domain bits are 1 XBAR, 2 NVD, 4 SYS. CLI `xbar_ndiv=74` emits mask 1 and requests a ceiling of about 555 MHz. The range is 74–163. The PMU path takes the lower of this ceiling and existing rail/thermal targets at startup, wake, retune and thermal recovery. It does not raise voltage or limit GPC to 555 MHz. In the reference experiment 600 and 675 MHz still produced mismatches. Dependence on XBAR is not proof of a defective crossbar.
- **Power telemetry:** `v100_pmu_power=0` alone does not disable fallback PMGR. An exact match in `v100_no_pmgr_sn` permits omission before upload only without INA3221, forced PMGR, VOLT overrides or power balancing, on the boot rail. No PWR_DEVICE copy-out and no fabricated wattage. The SD-186 exception requires successful fan/runtime setup, no unknown limits, exactly one sampled channel 0 at 300,000 mW and no active status shape. Other input configurations keep the guard. Stage 27 with `a=1` indicates model-based open-loop control, **not** a wattmeter. A latched adapter failure blocks further VOLT/PMGR calls. Temperature protection cannot bound input current.

### Ownership and evidence

Dedicated mode needs the standard character-device major free. Hybrid keeps stock modules, validates PCI-to-minor mappings and launches the application in a private mount namespace, dropping to the invoking user when started via sudo. It does not provide direct cross-driver CUDA P2P. IPC or RPC requires separate application support. The service is a oneshot, not a hotplug daemon.

The V6.1 lab observed 0.327–0.336 s for one module insertion with four cache hits, ~466 s for one deep miss and ~16 s for the first separate SMI query. These are distinct intervals. A clean memory run did not meet every performance target: GPU 2 traded speed for correctness. Validate independently after hardware, temperature or clock changes.

## Русский

### От полос к физическим страницам

Адрес CUDA не совпадает с номером строки HBM. Чередование адресов превращает локальный дефект в повторяющиеся полосы по всему буферу. Отрезать последние несколько ГиБ недостаточно. Zebra до выделения памяти проверяет битовую карту: один бит на физическую страницу 4 КиБ (PFN). На 16 ГиБ карта занимает 512 КиБ, на 32 ГиБ — 1 МиБ. Стоимость хранения не зависит от того, исключено десять страниц или миллион.

1. `packaging/bin/zebra-v100` выбирает 1–16 подходящих PCI-функций, проверяет владельцев и клиентов. `up` сохраняет прежнюю привязку и передаёт точный список BDF. BDF — адрес слота, а не идентификатор платы. Ядро проверяет чип, модель, геометрию памяти и InfoROM. Повтор OBD недопустим.
2. `kernel-open/nvidia/v100_zebra.h` ищет `nvidia-rs/zebra/zebra-<key>.zmap` через загрузчик прошивок. Ключ — OBD либо стабильный ECID. При MISS резервный ключ или отказ PBL требует глубокой калибровки. При HIT тестовых записей нет. При MISS прежнее содержимое VRAM может быть уничтожено. При пустой PBL и отсутствии защищённой WPR быстрая проверка охватывает верхние 64 МиБ и окна по всему адресу — суммарно 80/96 МиБ. `HEALTHY` означает чистую выборку, не проверку каждого бита.
3. Принудительная калибровка, ошибки или отсутствие условий для быстрого пути ведут к углублённому скану: взаимно обратные шаблоны, глобальные проходы и секторные пробы. Даже такой скан выборочный. WPR защищена и не объявляется исправной. Текущие PBL и защищённые диапазоны добавляются отдельно от сохранённой исходной маски.
4. `src/nvidia/src/mmu/zebra.rs` и `placement.rs` ограничивают физическое размещение. В `rmapi/memory.rs` у разных GPU свои маски, в том числе при разреженных ID. Для RM и UVM нужны пригодные физические страницы. Рассеянные чистые PFN не заменяют обязательный непрерывный выровненный диапазон. При сильной фрагментации запуск может быть отклонён даже при большом суммарном объёме.

В `status` объём до резервов RM равен `(все PFN − исключённые PFN) / 262144` ГиБ. В `smi` видна доступная приложению память после резервирования. Ни одно число не гарантирует размер одной аллокации, единую память, покрытие ECC или дальнейшую исправность.

### Паспорт и доверие

`zebra_format.h` и `verify()` проверяют 64-байтный заголовок little-endian. Смещения: 0 — `NVRSZMP7`, 8 — версия 2, 12 — нулевые флаги, 16 — OBD с дополнением нулями до 24 байт, 40 — число единиц, 44 — CRC32 IEEE карты, 48 — число PFN, 52 — 12 нулей. С байта 64 идут биты от младшего к старшему, 1 означает запрет. В v1 (`NVRSZMP6`) подразумевается 32 ГиБ, байты 48–63 нулевые. Проверяются размер, OBD, геометрия, резерв, CRC и число единиц.

CRC не подтверждает происхождение. Запись разрешайте только root. CLI проверяет экспорт sysfs и сохраняет его через временный файл, fsync и rename. Перед повторным сканом сделайте копию: автоматического объединения со старой маской нет. На GPU 2 стенда использовали **объединение** двух наблюдений. Ни паспорт, ни готовая политика платы не поставляются. Не переносите паспорт на другой OBD.

### Два разных отказа

- **Зависимость от частоты.** `v100_zebra_fabric_sn`, `v100_zebra_fabric_ndiv`, `v100_zebra_fabric_mask` — параллельные списки через запятую. Биты: 1 XBAR, 2 NVD, 4 SYS. CLI `xbar_ndiv=74` задаёт маску 1 и потолок около 555 МГц. Диапазон 74–163. При старте, пробуждении, перестройке и выходе из температурного ограничения выбирается меньшая из частот, допустимых профилем и штатными ограничениями. Напряжение не повышается, GPC не ограничивается до 555 МГц. На стенде ошибки возвращались при 600 и 675 МГц. Это не доказывает физический дефект самого XBAR.
- **Телеметрия питания.** Одного `v100_pmu_power=0` недостаточно. Точное совпадение OBD с `v100_no_pmgr_sn` позволяет пропустить PMGR до отправки таблиц только на загрузочном напряжении, без INA3221, принудительных PMGR/VOLT и балансировки. Нет запросов PWR_DEVICE и вымышленных ватт. Исключение SD-186 требует успешного запуска вентилятора и подсистемы PMU, отсутствия неизвестных лимитов, единственного опрашиваемого входа 0 с лимитом 300 000 мВт и отсутствия активной структуры статуса. В иных конфигурациях сохраняется защита. Stage 27 с `a=1` означает расчётный регулятор, **не** измерение мощности. Зафиксированный отказ блокирует дальнейшие вызовы VOLT/PMGR. Защита по температуре не ограничивает ток на входе.

### Владение и измерения

В Dedicated нужен свободный штатный major. В Hybrid стоковые модули остаются, CLI сверяет PCI с minor и запускает приложение в отдельном пространстве монтирования. При sudo возвращаются права вызывающего пользователя. Прямой CUDA P2P между разными драйверами не предоставляется. Для IPC/RPC нужна поддержка приложений. Служба запускается однократно, за hotplug не следит.

На стенде V6.1 вставка модуля с четырьмя HIT занимала 0,327–0,336 с, один глубокий MISS — около 466 с, первый отдельный запрос SMI — около 16 с. Это разные интервалы. Цена стабильности GPU 2 — снижение производительности. После смены железа, температуры или частот повторяйте независимую проверку.
