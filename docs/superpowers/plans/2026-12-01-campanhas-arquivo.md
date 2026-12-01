# Arquivo de campanhas — Plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Campanhas vencidas ou arquivadas na mão saem da lista Ativas e vão para a aba Arquivo (consultável, restaurável); apagar de vez só no arquivo; desativar some da UI.

**Architecture:** Campo `archived_at` em `campaigns`; `Campaign.ready` / `ready_on` exigem não arquivada; `archive_expired(day)` roda ao abrir `/campanhas` e no início de `run_send_cycle`; painel ganha ações `arquivar` / `restaurar` e gateia `apagar` / `ativar`; UI em abas Ativas | Arquivo.

**Tech Stack:** Python 3.13, sqlite3, `http.server` (painel), unittest.

**Spec:** `docs/superpowers/specs/2026-12-01-campanhas-arquivo-design.md`

**Commits:** neste PC o `git add` pode falhar com `Permission denied` em `.git/objects` (pasta de rede). Se o passo de commit falhar, siga para a próxima tarefa e faça os commits depois.

## Global Constraints

- `archived_at IS NULL` = lista Ativas; preenchido = Arquivo.
- Arquivar (manual ou auto) grava `archived_at` (ISO via `datetime('now')` do SQLite) e força `active = 0`.
- Restaurar limpa `archived_at`, mantém `active = 0`.
- Apagar só se arquivada; Desativar some da UI (ação `desativar` pode recusar com mensagem).
- Ativar com `valid_until` < hoje → `CampaignError` pedindo nova data.
- Rodízio / fixas / convites só veem `ready_on` (já filtrará arquivadas).
- Sem campo de “motivo do arquivo”; na aba Arquivo, se `valid_until` < day, rótulo discreto “vencida”.

---

## Mapa de arquivos

| Arquivo | Papel |
|---|---|
| `promo_livros/campaign_rules.py` | Helper `should_archive_for_day(valid_until, day)` (opcional; ou lógica só no store) |
| `promo_livros/campaign_store.py` | Coluna, dataclass, archive/restore/listas, delete gated, archive_expired, ready* |
| `promo_livros/campaign_panel.py` | Ações arquivar/restaurar; gates; auto-arquivo na listagem; aba |
| `promo_livros/campaign_pages.py` | Abas, status, botões por estado |
| `promo_livros/send_cycle.py` | Chama `archive_expired` no início do ciclo |
| `tests/test_campaign_store.py` | Store + migração + ready |
| `tests/test_campaign_panel.py` | Ações e redirect com `?aba=` |
| `tests/test_campaign_pages.py` | HTML das abas e detalhe |
| `tests/test_send_cycle.py` ou trecho em store/send | Garantir chamada no ciclo (se já houver teste de ciclo; senão unit do hook no store + smoke mínimo) |

---

### Task 1: Store — `archived_at`, archive/restore, listas, ready, delete gated, archive_expired

**Files:**
- Modify: `promo_livros/campaign_store.py`
- Modify: `tests/test_campaign_store.py`

**Interfaces:**
- `Campaign.archived_at: str | None = None`
- `Campaign.archived` property → `self.archived_at is not None`
- `ready` → também `not self.archived`
- `active_campaigns()` → `archived_at IS NULL`, order `position, id`
- `archived_campaigns()` → `archived_at IS NOT NULL`, order `archived_at DESC, id DESC`
- `archive(campaign_id)` → set `archived_at = datetime('now')`, `active = 0`; no-op se já arquivada ou id sumiu
- `restore(campaign_id)` → clear `archived_at`; no-op se não arquivada
- `delete(campaign_id)` → se não arquivada, `CampaignError("Só dá para apagar campanhas do arquivo.")`; senão DELETE
- `set_active(campaign_id, True)` → se campanha arquivada, `CampaignError`; se `valid_until` e hoje precisamos do day — **passar `day: str` opcional** ou validar só no panel. Preferência do plano: validação de data vencida fica no **panel** ao `ativar`; store `set_active(True)` recusa se `archived_at` preenchido.
- `archive_expired(day: str) -> int` → arquiva todas com `archived_at IS NULL` e `valid_until IS NOT NULL` e `valid_until < day`; devolve quantas arquivou
- `move` / `campaigns()`: `move` só entre ativas (ids com `archived_at IS NULL`). `campaigns()` pode continuar listando todas (útil em testes) **ou** ficar como alias de ativas — preferência: manter `campaigns()` = todas ordenadas por position (compat), e o painel usa `active_campaigns` / `archived_campaigns`.
- Migração: `_add_column_if_missing("campaigns", "archived_at")`
- `_CAMPAIGN_SELECT` e `_campaign()` incluem `c.archived_at`

- [ ] **Step 1: Write the failing tests**

Acrescentar em `tests/test_campaign_store.py`:

```python
class CampaignArchiveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.store = CampaignStore(Path(self.folder.name) / "board.sqlite")

    def tearDown(self) -> None:
        self.store.close()
        self.folder.cleanup()

    def _ready(self, name: str) -> int:
        campaign_id = self.store.create(name)
        self.store.add_image(campaign_id, f"data/campaigns/{campaign_id}/a.jpg")
        self.store.add_text(campaign_id, "Texto")
        return campaign_id

    def test_migration_adds_archived_at(self) -> None:
        path = Path(self.folder.name) / "legacy.sqlite"
        raw = sqlite3.connect(path)
        raw.executescript(_LEGACY_SCHEMA)
        raw.execute(
            "INSERT INTO campaigns (name, active, position, created_at) VALUES ('A', 1, 1, datetime('now'))"
        )
        raw.commit()
        raw.close()
        store = CampaignStore(path)
        try:
            columns = {
                row["name"]
                for row in store._connection.execute("PRAGMA table_info(campaigns)")
            }
            self.assertIn("archived_at", columns)
            campaign = store.campaign(1)
            self.assertIsNone(campaign.archived_at)
        finally:
            store.close()

    def test_archive_sets_stamp_and_deactivates(self) -> None:
        campaign_id = self._ready("A")
        self.store.archive(campaign_id)
        campaign = self.store.campaign(campaign_id)
        self.assertIsNotNone(campaign.archived_at)
        self.assertFalse(campaign.active)
        self.assertEqual(self.store.active_campaigns(), [])
        self.assertEqual([item.id for item in self.store.archived_campaigns()], [campaign_id])

    def test_ready_ignores_archived(self) -> None:
        campaign_id = self._ready("A")
        self.assertTrue(self.store.campaign(campaign_id).ready_on("2026-12-01"))
        self.store.archive(campaign_id)
        self.assertEqual(self.store.ready_rotating("2026-12-01"), [])
        self.assertEqual(self.store.ready_fixed("2026-12-01"), [])

    def test_restore_clears_archive_keeps_inactive(self) -> None:
        campaign_id = self._ready("A")
        self.store.archive(campaign_id)
        self.store.restore(campaign_id)
        campaign = self.store.campaign(campaign_id)
        self.assertIsNone(campaign.archived_at)
        self.assertFalse(campaign.active)

    def test_delete_only_when_archived(self) -> None:
        campaign_id = self._ready("A")
        with self.assertRaises(CampaignError):
            self.store.delete(campaign_id)
        self.store.archive(campaign_id)
        self.store.delete(campaign_id)
        self.assertIsNone(self.store.campaign(campaign_id))

    def test_archive_expired_by_valid_until(self) -> None:
        fresh = self._ready("Nova")
        old = self._ready("Velha")
        self.store.set_schedule(old, None, "2026-11-30")
        self.store.set_schedule(fresh, None, "2026-12-31")
        count = self.store.archive_expired("2026-12-01")
        self.assertEqual(count, 1)
        self.assertIsNotNone(self.store.campaign(old).archived_at)
        self.assertIsNone(self.store.campaign(fresh).archived_at)
        self.assertEqual(self.store.archive_expired("2026-12-01"), 0)

    def test_set_active_true_refuses_archived(self) -> None:
        campaign_id = self._ready("A")
        self.store.archive(campaign_id)
        with self.assertRaises(CampaignError):
            self.store.set_active(campaign_id, True)

    def test_move_only_reorders_active(self) -> None:
        first = self._ready("A")
        second = self._ready("B")
        self.store.archive(first)
        self.store.move(second, -1)
        active_ids = [item.id for item in self.store.active_campaigns()]
        self.assertEqual(active_ids, [second])
```

Atualizar `test_delete_removes_images_and_texts` existente: arquivar antes de `delete`, senão o teste quebra.

```python
def test_delete_removes_images_and_texts(self) -> None:
    campaign_id = self.store.create("A")
    image_id = self.store.add_image(campaign_id, "data/campaigns/1/a.jpg")
    text_id = self.store.add_text(campaign_id, "Texto")
    self.store.archive(campaign_id)
    self.store.delete(campaign_id)
    ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m unittest tests.test_campaign_store.CampaignArchiveTests -v`

Expected: FAIL (métodos/atributos ausentes) e/ou `test_delete_removes_images_and_texts` se já alterado.

- [ ] **Step 3: Implement store changes**

Em `campaign_store.py`:

1. Schema `_SCHEMA` / select: incluir `archived_at` na CREATE (bancos novos) e no SELECT:

```python
_CAMPAIGN_SELECT = """
SELECT c.id, c.name, c.active, c.position, c.fixed_clock, c.valid_until, c.archived_at,
    (SELECT COUNT(*) FROM campaign_images i WHERE i.campaign_id = c.id) AS image_count,
    (SELECT COUNT(*) FROM campaign_texts t WHERE t.campaign_id = c.id) AS text_count
FROM campaigns c
"""
```

2. `_migrate`: `self._add_column_if_missing("campaigns", "archived_at")`

3. Dataclass:

```python
@dataclass(frozen=True)
class Campaign:
    ...
    archived_at: str | None = None

    @property
    def archived(self) -> bool:
        return self.archived_at is not None

    @property
    def ready(self) -> bool:
        return self.active and not self.archived and self.image_count > 0 and self.text_count > 0
```

4. `_campaign`:

```python
archived_at=row["archived_at"],
```

(Tratar KeyError em bancos mid-migration não é necessário se migrate roda antes.)

5. Métodos:

```python
def active_campaigns(self) -> list[Campaign]:
    with self._lock:
        rows = self._connection.execute(
            _CAMPAIGN_SELECT + " WHERE c.archived_at IS NULL ORDER BY c.position, c.id"
        ).fetchall()
    return [_campaign(row) for row in rows]

def archived_campaigns(self) -> list[Campaign]:
    with self._lock:
        rows = self._connection.execute(
            _CAMPAIGN_SELECT + " WHERE c.archived_at IS NOT NULL ORDER BY c.archived_at DESC, c.id DESC"
        ).fetchall()
    return [_campaign(row) for row in rows]

def archive(self, campaign_id: int) -> None:
    with self._lock, self._connection:
        self._connection.execute(
            """
            UPDATE campaigns
            SET archived_at = COALESCE(archived_at, datetime('now')), active = 0
            WHERE id = ?
            """,
            (campaign_id,),
        )

def restore(self, campaign_id: int) -> None:
    with self._lock, self._connection:
        self._connection.execute(
            "UPDATE campaigns SET archived_at = NULL WHERE id = ?",
            (campaign_id,),
        )

def delete(self, campaign_id: int) -> None:
    with self._lock, self._connection:
        row = self._connection.execute(
            "SELECT archived_at FROM campaigns WHERE id = ?", (campaign_id,)
        ).fetchone()
        if row is None:
            return
        if row["archived_at"] is None:
            raise CampaignError("Só dá para apagar campanhas do arquivo.")
        self._connection.execute("DELETE FROM campaigns WHERE id = ?", (campaign_id,))

def set_active(self, campaign_id: int, active: bool) -> None:
    with self._lock, self._connection:
        if active:
            row = self._connection.execute(
                "SELECT archived_at FROM campaigns WHERE id = ?", (campaign_id,)
            ).fetchone()
            if row is not None and row["archived_at"] is not None:
                raise CampaignError("Restaure a campanha do arquivo antes de ativar.")
        self._connection.execute(
            "UPDATE campaigns SET active = ? WHERE id = ?",
            (1 if active else 0, campaign_id),
        )

def archive_expired(self, day: str) -> int:
    with self._lock, self._connection:
        cursor = self._connection.execute(
            """
            UPDATE campaigns
            SET archived_at = datetime('now'), active = 0
            WHERE archived_at IS NULL
              AND valid_until IS NOT NULL
              AND valid_until < ?
            """,
            (day,),
        )
        return int(cursor.rowcount)

def move(self, campaign_id: int, direction: int) -> None:
    with self._lock, self._connection:
        ids = [
            int(row["id"])
            for row in self._connection.execute(
                "SELECT id FROM campaigns WHERE archived_at IS NULL ORDER BY position, id"
            )
        ]
        ...  # mesmo swap de vizinhos de hoje
```

`ready_rotating` / `ready_fixed` / `ready_campaigns` já filtram via `ready`/`ready_on` se `ready` exige `not archived`.

- [ ] **Step 4: Run archive + delete tests**

Run: `python -m unittest tests.test_campaign_store -v`

Expected: PASS (incluindo migração legada e suites antigas).

- [ ] **Step 5: Commit**

```bash
git add promo_livros/campaign_store.py tests/test_campaign_store.py
git commit -m "feat: archived_at e arquivo no CampaignStore"
```

---

### Task 2: Pages — abas Ativas/Arquivo e detalhe por estado

**Files:**
- Modify: `promo_livros/campaign_pages.py`
- Modify: `tests/test_campaign_pages.py`

**Interfaces:**
- `render_campaign_list(active, archived, settings, *, notice, day, tab="ativas")`
  - `tab` in `{"ativas", "arquivo"}`; default `ativas`
  - Abas: Ativas com peso visual normal; Arquivo com classe `campaign-tab-muted` (cor/`opacity` menor)
  - Links: `/campanhas` e `/campanhas?aba=arquivo` (ou `href` relativo gerado)
  - Listagem conforme aba; “Nova campanha” só em Ativas
  - Linha do arquivo: sem ↑↓; link para detalhe; se `valid_until` e `day > valid_until`, pill “vencida”
- `campaign_status`: se `campaign.archived` → `("Arquivada", "neutral")` (antes de Desativada)
- `render_campaign_detail`:
  - Se arquivada: sem Desativar/Arquivar da ativa; botões Restaurar + Apagar de vez (confirm); link “← Arquivo” preferindo `?aba=arquivo`; Ativar não aparece até restaurar
  - Se não arquivada: Ativar só se `not active` (sem Desativar); botão Arquivar; sem Apagar

- [ ] **Step 1: Write the failing tests**

Em `tests/test_campaign_pages.py`, ajustar assinaturas existentes de `render_campaign_list` para passar lista ativa (e `archived=[]` ou keyword). Exemplos novos:

```python
def test_list_tabs_default_ativas(self) -> None:
    html = render_campaign_list(
        [Campaign(1, "Viva", True, 1, 1, 1)],
        [Campaign(2, "Mortinha", False, 2, 1, 1, archived_at="2026-12-01 10:00:00")],
        InviteSettings(None, 10),
        notice=None,
        day="2026-12-01",
        tab="ativas",
    )
    self.assertIn(">Ativas<", html)
    self.assertIn("aba=arquivo", html)
    self.assertIn("Viva", html)
    self.assertNotIn("Mortinha", html)
    self.assertIn("Nova campanha", html)

def test_list_arquivo_tab_is_muted_and_lists_archived(self) -> None:
    html = render_campaign_list(
        [],
        [Campaign(2, "Mortinha", False, 2, 1, 1, valid_until="2026-11-01", archived_at="2026-12-01 10:00:00")],
        InviteSettings(None, 10),
        notice=None,
        day="2026-12-01",
        tab="arquivo",
    )
    self.assertIn("campaign-tab-muted", html)
    self.assertIn("Mortinha", html)
    self.assertIn("vencida", html.lower())
    self.assertNotIn("Nova campanha", html)
    self.assertNotIn('value="subir"', html)

def test_detail_active_has_archive_not_delete_or_deactivate(self) -> None:
    html = render_campaign_detail(Campaign(1, "A", True, 1, 1, 1), [], [], notice=None)
    self.assertIn('value="arquivar"', html)
    self.assertNotIn('value="desativar"', html)
    self.assertNotIn('value="apagar"', html)

def test_detail_archived_has_restore_and_delete(self) -> None:
    html = render_campaign_detail(
        Campaign(1, "A", False, 1, 1, 1, archived_at="2026-12-01 10:00:00"),
        [],
        [],
        notice=None,
    )
    self.assertIn('value="restaurar"', html)
    self.assertIn('value="apagar"', html)
    self.assertNotIn('value="arquivar"', html)
    self.assertNotIn('value="ativar"', html)
```

Atualizar testes antigos que montam `Campaign(...)` e chamam `render_campaign_list([...], settings, ...)` para a nova assinatura `(active, archived, settings, ...)`.

- [ ] **Step 2: Run page tests — expect fail**

Run: `python -m unittest tests.test_campaign_pages -v`

- [ ] **Step 3: Implement pages**

Esboço de abas + CSS:

```python
CAMPAIGN_STYLE += """
.campaign-tabs { display: flex; gap: 16px; align-items: baseline; margin: 12px 0; border-bottom: 1px solid var(--line); padding-bottom: 8px; }
.campaign-tabs a { text-decoration: none; color: var(--muted); font-size: 0.95rem; }
.campaign-tabs a.active { color: var(--text); font-weight: 700; font-size: 1.05rem; }
.campaign-tabs a.campaign-tab-muted { opacity: 0.55; font-weight: 500; }
.campaign-tabs a.campaign-tab-muted.active { opacity: 0.75; font-weight: 600; }
"""

def render_campaign_list(
    active: list[Campaign],
    archived: list[Campaign],
    settings: InviteSettings,
    *,
    notice: str | None,
    day: str = "",
    tab: str = "ativas",
) -> str:
    on_archive = tab == "arquivo"
    items = archived if on_archive else active
    rows = "".join(
        _archive_row(c, day) if on_archive else _list_row(c, day) for c in items
    )
    ...
    tabs = f"""
      <nav class="campaign-tabs" aria-label="Listas de campanhas">
        <a href="/campanhas" class="{"active" if not on_archive else ""}">Ativas</a>
        <a href="/campanhas?aba=arquivo" class="campaign-tab-muted{" active" if on_archive else ""}">Arquivo</a>
      </nav>
    """
    new_form = "" if on_archive else """... form Nova campanha ..."""
```

Detalhe: ramificar footer de ações conforme `campaign.archived`.

Texto de ajuda da agenda: trocar “deixa de sair” por algo como “depois da data a campanha vai sozinha para o Arquivo”.

- [ ] **Step 4: Run page tests — expect pass**

Run: `python -m unittest tests.test_campaign_pages -v`

- [ ] **Step 5: Commit**

```bash
git add promo_livros/campaign_pages.py tests/test_campaign_pages.py
git commit -m "feat: abas Ativas/Arquivo na UI de campanhas"
```

---

### Task 3: Panel — ações, auto-arquivo na lista, ativar com data, redirects

**Files:**
- Modify: `promo_livros/campaign_panel.py`
- Modify: `tests/test_campaign_panel.py`
- Possibly: `promo_livros/dashboard.py` se a query `?aba=` não chegar ao `page()` (ler abaixo)

**Dashboard wiring:** confirmar como GET `/campanhas` lê query string. Se `page()` não recebe query, estender callback para `page(tab: str | None = None)` ou ler de um holder; o mínimo é o `dashboard` passar `aba` de `urlparse` para `render` via panel.

Buscar em `dashboard.py` o handler de `/campanhas` e passar `aba`.

- [ ] **Step 1: Write failing panel tests**

```python
def test_archive_action_moves_to_arquivo(self) -> None:
    campaign_id = self._ready("A")
    target = self.panel["action"]({"acao": ["arquivar"], "id": [str(campaign_id)]})
    self.assertEqual(target, "/campanhas?aba=arquivo")
    self.assertIsNotNone(self.campaigns.campaign(campaign_id).archived_at)
    self.assertFalse(self.campaigns.campaign(campaign_id).active)

def test_restore_and_activate_with_expired_date(self) -> None:
    campaign_id = self._ready("A")
    self.campaigns.set_schedule(campaign_id, None, "2026-11-01")
    self.campaigns.archive(campaign_id)
    self.panel["action"]({"acao": ["restaurar"], "id": [str(campaign_id)]})
    self.assertIsNone(self.campaigns.campaign(campaign_id).archived_at)
    self.panel["action"]({"acao": ["ativar"], "id": [str(campaign_id)]})
    self.assertIn("validade", self.panel["detail"](campaign_id).lower())
    self.assertFalse(self.campaigns.campaign(campaign_id).active)
    self.panel["action"](
        {"acao": ["agenda"], "id": [str(campaign_id)], "fixed_clock": [""], "valid_until": ["2026-12-31"]}
    )
    self.panel["action"]({"acao": ["ativar"], "id": [str(campaign_id)]})
    self.assertTrue(self.campaigns.campaign(campaign_id).active)

def test_delete_refuses_active_and_works_on_archived(self) -> None:
    campaign_id = self._ready("A")
    self.panel["action"]({"acao": ["apagar"], "id": [str(campaign_id)]})
    self.assertIsNotNone(self.campaigns.campaign(campaign_id))
    self.campaigns.archive(campaign_id)
    target = self.panel["action"]({"acao": ["apagar"], "id": [str(campaign_id)]})
    self.assertEqual(target, "/campanhas?aba=arquivo")
    self.assertIsNone(self.campaigns.campaign(campaign_id))

def test_list_page_auto_archives_expired(self) -> None:
    campaign_id = self._ready("Velha")
    self.campaigns.set_schedule(campaign_id, None, "2026-11-02")
    html = self.panel["page"]()
    self.assertIsNotNone(self.campaigns.campaign(campaign_id).archived_at)
    self.assertNotIn("Velha", html)  # aba ativas default
```

Atualizar `test_move_and_toggle`: trocar `desativar` por `arquivar` e assert `archived_at`.

Atualizar `test_delete_removes_the_folder`: arquivar antes ou usar ação após archive.

Atualizar `test_list_shows_status_labels`: campanha vencida some das ativas após `page()` / listar ativas.

- [ ] **Step 2: Run panel tests — expect fail**

Run: `python -m unittest tests.test_campaign_panel -v`

- [ ] **Step 3: Implement panel + dashboard query**

Em `campaign_panel.py`:

```python
def page(tab: str = "ativas") -> str:
    day = current_day()
    campaigns.archive_expired(day)
    return render_campaign_list(
        campaigns.active_campaigns(),
        campaigns.archived_campaigns(),
        read_invite_settings(board),
        notice=take_notice(),
        day=day,
        tab="arquivo" if tab == "arquivo" else "ativas",
    )
```

Em `action`:

```python
if kind == "apagar":
    campaigns.delete(campaign_id)  # raises se ativa
    _remove_folder(campaign_id)
    holder["notice"] = "Campanha apagada."
    return "/campanhas?aba=arquivo"
if kind == "arquivar":
    campaigns.archive(campaign_id)
    holder["notice"] = "Campanha arquivada."
    return "/campanhas?aba=arquivo"
if kind == "restaurar":
    campaigns.restore(campaign_id)
    holder["notice"] = "Campanha restaurada. Ative de novo quando a agenda estiver certa."
    return f"/campanhas/{campaign_id}"
```

Em `_edit` para `ativar`:

```python
if kind == "ativar":
    campaign = campaigns.campaign(campaign_id)
    if campaign is None:
        return "Campanha não encontrada."
    day = current_day()
    if campaign.valid_until and day > campaign.valid_until:
        raise CampaignError(
            "A data de validade já passou. Salve uma nova data em Agenda antes de ativar."
        )
    campaigns.set_active(campaign_id, True)
    return "Campanha ativada."
if kind == "desativar":
    raise CampaignError("Para tirar do rodízio, use Arquivar.")
```

Dashboard: onde monta GET `/campanhas`, parse `aba` e chame `page(tab=...)`.

Exemplo (ajustar ao código real):

```python
from urllib.parse import parse_qs, urlparse
...
query = parse_qs(urlparse(self.path).query)
tab = (query.get("aba") or ["ativas"])[0]
html = self.app.campaigns_page(tab=tab)  # ou callbacks["page"](tab)
```

Se `CampaignCallbacks` tipa `page: Callable[[], str]`, mudar para `Callable[..., str]` ou `Callable[[str], str]` com default.

- [ ] **Step 4: Run panel tests — expect pass**

Run: `python -m unittest tests.test_campaign_panel -v`

- [ ] **Step 5: Commit**

```bash
git add promo_livros/campaign_panel.py promo_livros/dashboard.py tests/test_campaign_panel.py
git commit -m "feat: arquivar/restaurar no painel e auto-arquivo na lista"
```

---

### Task 4: Ciclo de envio chama `archive_expired`

**Files:**
- Modify: `promo_livros/send_cycle.py`
- Modify: `tests/test_campaign_send.py` **ou** criar/estender teste de ciclo se existir `tests/test_send_cycle.py`

- [ ] **Step 1: Write failing test**

Preferência: teste focado no ciclo. Se não houver harness de `run_send_cycle`, adicionar em `tests/test_campaign_send.py` um teste mínimo que mocka/instancia stores e chama `run_send_cycle` com client stub — **ou** extrair nada e testar indireto:

Opção YAGNI (recomendada se ciclo for pesado de montar): em `tests/test_campaign_send.py`, no setUp das suites de send, antes de publish, o send_cycle já terá chamado archive. Adicionar teste em arquivo novo `tests/test_send_cycle_archive.py`:

```python
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

from promo_livros.board_store import BoardStore
from promo_livros.campaign_store import CampaignStore
from promo_livros.models import AppConfig
from promo_livros.polls import PollStore
from promo_livros.send_cycle import run_send_cycle


class SendCycleArchiveTests(unittest.TestCase):
    def test_cycle_archives_expired_before_sends(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        db = root / "board.sqlite"
        board = BoardStore(db)
        polls = PollStore(db)
        campaigns = CampaignStore(db)
        self.addCleanup(board.close)
        self.addCleanup(polls.close)
        self.addCleanup(campaigns.close)
        campaign_id = campaigns.create("Velha")
        campaigns.add_image(campaign_id, "data/campaigns/1/a.jpg")
        campaigns.add_text(campaign_id, "Oi")
        campaigns.set_schedule(campaign_id, None, "2026-11-01")
        config = MagicMock(spec=AppConfig)
        config.whatsapp_groups = []
        config.sending_enabled = True  # se o ciclo não lê isso direto, ok
        client = MagicMock()
        # Desligar envio no board se necessário:
        if hasattr(board, "set_sending_enabled"):
            board.set_sending_enabled(False)
        run_send_cycle(
            config, board, polls, campaigns, client,
            root=root,
            now=datetime(2026, 12, 1, 12, 0, 0),
        )
        self.assertIsNotNone(campaigns.campaign(campaign_id).archived_at)
```

Ajustar `AppConfig` / `set_sending_enabled` ao que o projeto realmente usa (copiar padrão de `test_campaign_send.py`).

- [ ] **Step 2: Run — expect fail** (ainda não arquiva no ciclo)

- [ ] **Step 3: Implement**

Em `run_send_cycle`, primeira linha útil:

```python
day = now.date().isoformat()
campaigns.archive_expired(day)
```

(Confirmar timezone: o resto do app usa `current_day()` do painel; no ciclo, `now` já é o relógio da app — usar `now.strftime("%Y-%m-%d")` se for o padrão em `campaign_send.py`.)

- [ ] **Step 4: Run test — expect pass**

- [ ] **Step 5: Commit**

```bash
git add promo_livros/send_cycle.py tests/test_send_cycle_archive.py
git commit -m "feat: auto-arquivo de campanhas vencidas no ciclo de envio"
```

---

### Task 5: Regressão completa e critérios de pronto

- [ ] **Step 1: Run full campaign suite**

```bash
python -m unittest tests.test_campaign_store tests.test_campaign_pages tests.test_campaign_panel tests.test_campaign_send tests.test_campaign_rules tests.test_send_cycle_archive -v
```

Expected: PASS

- [ ] **Step 2: Manual smoke (se painel local)**

1. Abrir `/campanhas` → aba Ativas default; Arquivo mais apagadinho.
2. Criar/usar campanha, setar `valid_until` ontem, recarregar → some das ativas, aparece no Arquivo.
3. Arquivar manual → Arquivo; Restaurar → inativa; ativar com data velha → erro; nova data + ativar → ok.
4. Apagar só no arquivo.

- [ ] **Step 3: Commit final se sobrar diff de docs/ajustes**

```bash
git add docs/superpowers/specs/2026-12-01-campanhas-arquivo-design.md
git commit -m "docs: spec de arquivo de campanhas"
```

(Se o spec ainda estiver untracked por falha de permissão anterior.)

---

## Spec coverage checklist

| Requisito (spec) | Task |
|---|---|
| `archived_at` + migração | 1 |
| Arquivar manual → inactive + stamp | 1, 3 |
| `archive_expired` no painel e no ciclo | 3, 4 |
| Listas ativas/arquivo | 1, 2 |
| Rodízio ignora arquivadas | 1 (`ready`) |
| Restaurar mantém inactive | 1, 3 |
| Ativar com validade vencida recusa | 3 |
| Apagar só arquivada + confirmação UI | 1, 2, 3 |
| Remover Desativar | 2, 3 |
| Abas Ativas default / Arquivo muted | 2 |
| Sem motivo persistido; pill vencida no arquivo | 2 |

## Placeholder / consistency review

- Nomes fixos: `archive`, `restore`, `archive_expired`, `active_campaigns`, `archived_campaigns`, ações `arquivar`/`restaurar`.
- Query `?aba=arquivo` consistente entre pages, panel redirects e dashboard.
- `delete` gated no store (fonte da verdade); panel só trata a mensagem.
- Testes antigos de `delete` / `desativar` / `render_campaign_list` atualizados nas tasks 1–3.
