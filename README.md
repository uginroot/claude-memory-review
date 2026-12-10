# claude-memory-review

Скилл для [Claude Code](https://claude.com/claude-code): ревизия файловой памяти (`~/.claude/projects/*/memory`).

Скилл подходит для любой работы, не только для программирования: бухгалтерия, юриспруденция, аналитика, тексты, учёба, личные дела. Проверки для работы с кодом (git, PR, деплой) помечены «только для программирования».

Скилл помогает убрать из памяти то, из-за чего Claude путается:
- разборы закрытых случаев, сданные задачи и снимки статусов;
- дубли между заметками и с `CLAUDE.md`;
- противоречия между заметками, скиллами и первоисточниками (файлы, документы, таблицы, код);
- битые ссылки и расхождения индекса `MEMORY.md`;
- слишком большие заметки.

Механические правки скилл делает после одного подтверждения. По каждому пункту, где нужно решение, скилл задаёт вопрос с вариантами ответа и рекомендацией.

## Установка

```bash
git clone https://github.com/uginroot/claude-memory-review.git ~/src/claude-memory-review
ln -s ~/src/claude-memory-review/skills/memory-review ~/.claude/skills/memory-review
```

## Запуск

Скажи Claude: «проведи ревизию памяти» или вызови `/memory-review`.

Скрипт проверок можно запускать и без Claude:

```bash
python3 ~/.claude/skills/memory-review/scripts/memory_audit.py locate
python3 ~/.claude/skills/memory-review/scripts/memory_audit.py audit --dir <каталог памяти>
python3 ~/.claude/skills/memory-review/scripts/memory_audit.py backup --dir <каталог памяти>
python3 ~/.claude/skills/memory-review/scripts/memory_audit.py fix --dir <каталог памяти>
```

`fix` меняет только механику: битые ссылки `[[...]]`, записи индекса и пустые хвосты «см. .». Перед `fix` сделай `backup`.

## Формат памяти

Скилл ожидает формат Claude Code: каталог с `MEMORY.md` (индекс со ссылками `[текст](file.md)`) и заметками с frontmatter `name`, `description`, `metadata.type`.
