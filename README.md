# AV2 Codec Tool Dependency Graph & Optimizer

Инструмент для анализа зависимостей между coding tools (рулями) кодека AV2/AVM.
Строит граф зависимостей/конфликтов и решает задачу оптимизации — например,
находит конфигурацию с максимальным покрытием рулей для видео-стрима.

**Источник данных:** AV2 Spec Draft (9 Jan 2025), секции 5.4.x (sequence header),
5.18 (frame header), 5.19+ (block level).

---

## Быстрый старт

```bash
# Установка зависимостей
pip install -r requirements.txt

# Статистика графа
python -m av2graph stats

# Максимальное покрытие рулей для стрима (KEY + INTER кадры)
python -m av2graph max-coverage

# Информация о конкретном инструменте
python -m av2graph query enable_tip

# Каскад отключения
python -m av2graph what-if --disable enable_tip --disable enable_tcq

# Визуализация (генерирует DOT-файл; SVG/PNG если установлен Graphviz)
python -m av2graph visualize --solution
```

---

## Архитектура

```
SpecGraphExp/
├── data/
│   ├── tools.yaml              # 136 coding tools (узлы графа)
│   └── relationships.yaml      # 63 ребра + 5 context rules
├── av2graph/
│   ├── model.py                # Модель данных: Tool, Edge, ToolGraph
│   ├── loader.py               # YAML → ToolGraph + валидация
│   ├── graph.py                # NetworkX граф + запросы
│   ├── solver.py               # Z3 constraint solver
│   ├── stream.py               # Multi-frame оптимизация
│   ├── viz.py                  # Graphviz визуализация
│   └── cli.py                  # CLI интерфейс (click)
├── tests/                      # 36 тестов (pytest)
├── output/                     # Сгенерированные DOT/SVG/PNG файлы
└── requirements.txt
```

### Поток данных

```
tools.yaml + relationships.yaml
        │
        ▼
    loader.py  ──→  ToolGraph (in-memory)
        │                │
        ├────────────────┤
        ▼                ▼
    graph.py         solver.py / stream.py
   (NetworkX          (Z3 Optimize)
    запросы)              │
        │                 ▼
        ▼            StreamConfig
    viz.py           (оптимальная
   (Graphviz)         конфигурация)
        │
        ▼
   .dot / .svg / .png
```

---

## Модель данных

### Инструменты (Tools)

Каждый coding tool спецификации — узел графа с атрибутами:

| Поле | Описание | Значения |
|------|----------|----------|
| `id` | Уникальный идентификатор | `enable_tcq`, `allow_bawp`, `use_optflow`... |
| `name` | Читаемое имя | "Trellis Coded Quantization" |
| `level` | Уровень иерархии | `sequence`, `frame`, `block` |
| `category` | Функциональная категория | `partition`, `segment`, `intra`, `inter`, `scc`, `transform_quant`, `filter`, `other` |
| `domain` | Тип значения | `bool`, `enum` (со списком значений), `int_range` (с min/max) |
| `frame_context` | Контекст применимости | `all`, `intra_only`, `inter_only`, `non_lossless` |
| `spec_section` | Секция спецификации | "5.4.5", "5.18" |

#### Распределение по уровням

| Уровень | Количество | Описание |
|---------|-----------|----------|
| **sequence** | 87 | Задаются в sequence header, общие для всего стрима |
| **frame** | 32 | Переключаются покадрово в frame header |
| **block** | 17 | Сигнализируются поблочно в битстриме |

#### Распределение по категориям

| Категория | Кол-во | Примеры |
|-----------|--------|---------|
| **inter** | 62 | TIP, BAWP, warp modes, optical flow, compound prediction |
| **transform_quant** | 24 | TCQ, IST, DDT, CCTX, parity hiding, delta Q |
| **filter** | 14 | CDEF, GDF, loop restoration, CCSO |
| **scc** | 11 | Screen content, IBC, palette, integer MV |
| **intra** | 9 | DIP, MRLS, CFL, MHCCP, IBP |
| **partition** | 7 | SDP, ext partitions, superblock size |
| **other** | 5 | single_picture_header, film grain, tile info |
| **segment** | 4 | Extended segments, segment info |

### Связи (Relationships)

5 типов рёбер между инструментами:

| Тип | Кол-во | Семантика | Z3 формула |
|-----|--------|-----------|------------|
| **gates** | 44 | Seq включает/выключает frame/block tool | `target=ON → source=ON` |
| **requires** | 12 | Target нуждается в source (+ compound conditions) | `target=ON → source=ON ∧ extra` |
| **conflicts** | 5 | Взаимоисключение или принудительное отключение | `¬(A ∧ B)` или `A → ¬B` |
| **forces** | 2 | Source=ON заставляет target принять конкретное значение | `A → (B == val)` |
| **context** | 5 правил | Тип кадра/цвета/lossless убивает набор tools | Фиксация переменных |

#### Иерархическое гейтирование (gates)

Трёхуровневая иерархия: sequence → frame → block.
Tool нижнего уровня может быть активен только если его "родитель" включён.

```
enable_tcq (seq) ──gates──▶ allow_tcq (frame)
enable_bawp (seq) ──gates──▶ allow_bawp (frame) ──gates──▶ use_bawp_block (block)
enable_tip (seq) ──gates──▶ tip_frame_mode (frame)
                  ──gates──▶ allow_tip_hole_fill (frame)
enable_restoration (seq) ──gates──▶ use_wiener_ns (block)
                          ──gates──▶ use_pc_wiener (block)
```

#### Зависимости (requires)

Некоторые tools требуют включения других tools. Есть простые и составные условия:

```
enable_uneven_4way_partitions  ← requires ← enable_ext_partitions
enable_tip_hole_fill           ← requires ← enable_tip
enable_tip_refinemv            ← requires ← enable_tip AND (enable_opfl_refine≠0 OR enable_refinemv)
enable_tip_explicit_qp         ← requires ← enable_tip AND enable_lf_sub_pu
enable_six_param_warp_delta    ← requires ← seq_enabled_motion_mode_deltawarp
```

#### Конфликты (conflicts)

Пары tools, которые не могут быть активны одновременно:

| Tool A | Tool B | Тип |
|--------|--------|-----|
| `use_256x256_superblock` | `use_128x128_superblock` | mutex (XOR) |
| `cdef_on_skip_txfm_always_on` | `cdef_on_skip_txfm_disabled` | mutex (XOR) |
| `use_optflow` | `use_refinemv` | mutex (на уровне блока) |
| `use_bru` | `use_ref_frame_mvs` | force_off (BRU=ON → TMVP=OFF) |
| `force_integer_mv` | `allow_high_precision_mv` | force_off |

#### Принудительные значения (forces)

| Если | То |
|------|----|
| `enable_fsc = ON` | `enable_idtx_intra = ON` (принудительно) |
| `enable_tcq = ON` И `choose_tcq_per_frame = OFF` | `enable_parity_hiding = OFF` (принудительно) |

#### Контекстные правила (context)

Определённые условия убивают целые группы tools:

| Контекст | Убивает | Включает |
|----------|---------|----------|
| `single_picture_header_flag = 1` | ~31 inter/motion tool | — |
| `FrameIsIntra` (KEY_FRAME) | ~26 inter tools | 5 intra tools (DIP, DPCM, IBC...) |
| `FrameIsInter` (INTER_FRAME) | 5 intra-only tools | ~16 inter tools |
| `Monochrome = 1` | 9 chroma tools (CFL, SDP, CCTX...) | — |
| `CodedLossless = 1` | 9 filter/quant tools | — |

---

## Z3 Solver

Задача оптимизации формулируется как **Max-SAT** с помощью Z3 `Optimize()`:

1. Каждый tool — переменная (Bool для boolean, Int для enum/int_range)
2. Каждое ребро — ограничение (implication, exclusion, equality)
3. Целевая функция: `maximize Σ(active_tools)`

### Стрим-модель

Стрим состоит из:
- **Общие seq-level переменные** — одни на весь стрим
- **Per-frame переменные** — отдельные для каждого типа кадра

```
covered(tool) = active_in_KEY_FRAME(tool) ∨ active_in_INTER_FRAME(tool)
maximize Σ covered(tool)
```

Это позволяет покрыть больше tools, чем в одном кадре, потому что intra и inter tools
живут в разных типах кадров.

### Результаты оптимизации

| Сценарий | Покрытие | Детали |
|----------|----------|--------|
| **Стрим (KEY + INTER)** | **131/136 (96.3%)** | Максимум для цветного, lossy видео |
| Только intra (KEY_FRAME) | 108/136 (79.4%) | Нет inter tools |
| Monochrome стрим | 122/136 (89.7%) | Нет chroma tools |

**5 неактивных tools при максимальном покрытии:**

| Tool | Причина |
|------|---------|
| `single_picture_header_flag` | Убило бы все inter tools |
| `use_128x128_superblock` | Конфликт с `use_256x256_superblock` |
| `cdef_on_skip_txfm_always_on` | Конфликт с `cdef_on_skip_txfm_disabled` |
| `use_bru` | Конфликт с `use_ref_frame_mvs` |
| `use_refinemv` | Конфликт с `use_optflow` |

---

## CLI Reference

### `python -m av2graph stats`

Показывает статистику графа: количество узлов, рёбер, распределение по уровням и категориям.

### `python -m av2graph list-tools`

Выводит список всех tools с фильтрацией.

```bash
# Все tools
python -m av2graph list-tools

# Только block-level
python -m av2graph list-tools --level block

# Только inter-категория
python -m av2graph list-tools --category inter
```

### `python -m av2graph max-coverage`

Находит конфигурацию с максимальным покрытием рулей.

```bash
# По умолчанию: KEY + INTER кадры
python -m av2graph max-coverage

# Только intra
python -m av2graph max-coverage --frame-types key

# Monochrome
python -m av2graph max-coverage --monochrome

# Lossless
python -m av2graph max-coverage --lossless

# JSON вывод (для автоматизации)
python -m av2graph max-coverage --format json

# Компактный вывод (только списки ON/OFF)
python -m av2graph max-coverage --format compact
```

### `python -m av2graph query <tool_id>`

Информация о конкретном инструменте: prerequisites, dependents, conflicts, cascade.

```bash
python -m av2graph query enable_tip
```

Выводит:
- Базовая информация (level, category, spec section)
- **Prerequisites** — какие tools нужно включить, чтобы данный tool работал
- **Dependents** — какие tools зависят от данного
- **Conflicts** — с какими tools конфликтует
- **If disabled** — какие tools каскадно отключатся

### `python -m av2graph what-if`

Каскадный эффект отключения одного или нескольких tools.

```bash
# Отключить один tool
python -m av2graph what-if --disable enable_tip

# Отключить несколько
python -m av2graph what-if -d enable_tip -d enable_tcq -d enable_restoration
```

### `python -m av2graph visualize`

Генерирует граф-визуализацию. Без установленного Graphviz сохраняет `.dot` файл
(можно открыть на [edotor.net](https://edotor.net) или [viz-js.com](https://viz-js.com)).
С Graphviz — рендерит SVG/PNG/PDF.

```bash
# Полный граф с подсветкой max-coverage решения
python -m av2graph visualize --solution

# Только inter-категория
python -m av2graph visualize --category inter

# Дерево зависимостей для конкретного tool
python -m av2graph visualize --tool enable_tip

# Только конфликты
python -m av2graph visualize --conflicts-only

# PNG формат с кастомным путём
python -m av2graph visualize --format png --output my_graph
```

#### Легенда визуализации

**Формы узлов (по уровню):**
- ▭ Прямоугольник — sequence level
- ⬭ Эллипс — frame level
- ◇ Ромб — block level

**Цвета узлов (по категории):**
- 🔵 Синий — partition
- 🟢 Зелёный — intra
- 🟠 Оранжевый — inter
- 🟣 Фиолетовый — scc
- 🔴 Красный — transform/quant
- 🩵 Бирюзовый — filter
- ⚪ Серый — other

**Стили рёбер (по типу):**
- ──── Сплошная чёрная — gates
- - - - Пунктирная синяя — requires
- ····· Точечная красная (двунаправленная) — conflicts
- ━━━━ Жирная зелёная — forces

**В режиме `--solution`:**
- Залитые цветом узлы — активные tools
- Серые узлы — неактивные tools

---

## Python API

Можно использовать модули напрямую из Python:

```python
from av2graph.loader import load_graph
from av2graph.graph import build_nx_graph, get_ancestors, get_descendants, get_conflicts, get_stats
from av2graph.solver import ToolSolver
from av2graph.stream import StreamSolver, FrameType
from av2graph.viz import render_full_graph, render_feature_tree

# Загрузка графа
graph = load_graph()

# NetworkX граф и запросы
G = build_nx_graph(graph)
print(get_stats(G))
print(get_ancestors(G, "enable_uneven_4way_partitions"))  # {'enable_ext_partitions'}
print(get_descendants(G, "enable_tip"))                    # {'tip_frame_mode', 'allow_tip_hole_fill', ...}
print(get_conflicts(G, "use_256x256_superblock"))          # {'use_128x128_superblock'}

# Solver: max coverage с контекстом
solver = ToolSolver(graph, context={"FrameIsIntra": True})
result = solver.maximize_coverage()
print(f"Coverage: {result['active_count']}/{result['total_count']}")

# Solver: prerequisites
prereqs = solver.find_prerequisites("enable_tip_refinemv")
print(prereqs)  # {'enable_tip', 'enable_opfl_refine'} или {'enable_tip', 'enable_refinemv'}

# Solver: what-if
forced_off = solver.what_if_disable("enable_tip")
print(forced_off)  # {'tip_frame_mode', 'allow_tip_hole_fill'}

# Stream solver: multi-frame оптимизация
ss = StreamSolver(graph)
sr = ss.maximize_stream_coverage(
    frame_types=[FrameType.KEY_FRAME, FrameType.INTER_FRAME],
    extra_context={"Monochrome": True},
)
print(f"Stream coverage: {sr.active_count}/{sr.total_count}")

# Визуализация
render_full_graph(graph, solution=result["assignment"], output_path="output/my_graph")
render_feature_tree(graph, "enable_tip", output_path="output/tip_tree")
```

---

## Как обновлять данные

Все данные о tools и их связях хранятся декларативно в YAML:

### Добавить новый tool

Редактируем `data/tools.yaml`:

```yaml
  - id: enable_new_feature
    name: "New Feature Name"
    level: sequence          # sequence | frame | block
    category: inter          # partition | segment | intra | inter | scc | transform_quant | filter | other
    domain: { type: bool }   # или { type: enum, values: [0, 1, 2] }
    frame_context: inter_only # all | intra_only | inter_only | non_lossless
    spec_section: "5.4.5"
    description: "Description of the new feature"
```

### Добавить связь

Редактируем `data/relationships.yaml`:

```yaml
  # Гейтирование
  - type: gates
    source: enable_new_feature
    target: allow_new_feature
    notes: "Frame-level gated by seq-level"

  # Зависимость с compound условием
  - type: requires
    source: enable_existing_tool
    target: enable_new_feature
    condition:
      also_requires_any:
        - { tool: enable_other_tool, op: "!=", value: 0 }
    notes: "Requires existing_tool AND other_tool"

  # Конфликт
  - type: conflicts
    source: enable_new_feature
    target: enable_conflicting_feature
    conflict_type: mutex       # mutex | force_off | conditional_force_off
    notes: "Cannot both be active"
```

### Добавить контекстное правило

```yaml
context_rules:
  - context_variable: NewContext
    context_value: true
    kills_tools:
      - tool_a
      - tool_b
    enables_tools:
      - tool_c
    notes: "Explanation"
```

### Валидация после изменений

```bash
python -m pytest tests/ -v
```

Тесты проверяют:
- Все ID в рёбрах ссылаются на существующие tools
- Граф gates/requires — DAG (нет циклов)
- Конфликты соблюдаются в решениях солвера
- Количество tools по уровням и категориям

---

## Зависимости

| Пакет | Версия | Назначение |
|-------|--------|------------|
| networkx | ≥3.0 | Графовые структуры и алгоритмы |
| pyyaml | ≥6.0 | Парсинг YAML конфигураций |
| pydantic | ≥2.0 | Валидация данных |
| z3-solver | ≥4.12 | SAT/SMT solver для оптимизации |
| graphviz | ≥0.20 | Python-обёртка для Graphviz |
| click | ≥8.0 | CLI фреймворк |
| tabulate | ≥0.9 | Форматирование таблиц |
| pytest | ≥7.0 | Тестирование |

Для рендеринга SVG/PNG нужно дополнительно установить
[Graphviz](https://graphviz.org/download/) и добавить в PATH.
Без него визуализация сохраняет `.dot` файлы.

---

## Тесты

```bash
# Все тесты
python -m pytest tests/ -v

# Только solver
python -m pytest tests/test_solver.py -v

# Только stream
python -m pytest tests/test_stream.py -v
```

36 тестов покрывают:
- **Loader**: загрузка YAML, подсчёт tools, валидация ссылок
- **Graph**: построение NetworkX, ancestors/descendants, conflicts, DAG-проверка
- **Solver**: max coverage, gate propagation, conflict enforcement, force propagation, context constraints, prerequisites, what-if, config validation
- **Stream**: multi-frame coverage, frame-type isolation, monochrome/lossless, coverage comparison
