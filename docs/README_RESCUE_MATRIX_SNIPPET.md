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
