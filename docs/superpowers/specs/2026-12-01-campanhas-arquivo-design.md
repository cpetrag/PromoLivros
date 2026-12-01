# Arquivo de campanhas (vencimento + consulta)

## Objetivo

Na área de campanhas, manter só as **ativas** na lista principal e mandar as que acabaram (ou que você arquivar) para um **arquivo** consultável. Continua dando para apagar de vez, mas só a partir do arquivo, com confirmação.

Já existem hoje: `valid_until`, apagar campanha e o toggle ativar/desativar. Este design adiciona arquivo, remove o papel de “desativar” e ajusta a UI.

## Fora de escopo

- Exportar arquivo para CSV/PDF.
- Apagar em lote ou limpeza automática do arquivo por idade.
- Mover fotos para outra pasta ao arquivar (ficam em `data/campaigns/{id}/`).
- Soft-delete separado de arquivo (arquivo = soft off; apagar = hard delete).

## Decisões

| Tema | Escolha |
| --- | --- |
| O que vai pro arquivo | Vencimento automático (`valid_until` < hoje) + botão **Arquivar** |
| Desativar | Removido da UI; arquivar já deixa inativa |
| Depois do arquivo | Consultar, **Restaurar**, **Apagar de vez** (só no arquivo, com confirmação) |
| UI | Abas na mesma `/campanhas`: **Ativas** (padrão, destaque) e **Arquivo** (mais apagadinha) |
| Persistência | Campo `archived_at` na tabela `campaigns` |

## Dados

Na tabela `campaigns`, coluna nova:

```sql
archived_at TEXT  -- NULL = ativa na lista; ISO datetime = no arquivo
```

Migração: `_add_column_if_missing("campaigns", "archived_at")`, no mesmo padrão de `valid_until` / `fixed_clock`.

Ao arquivar (manual ou automático): grava `archived_at` e força `active = 0`.  
Ao restaurar: limpa `archived_at`; deixa `active = 0` até o usuário ativar de novo.  
Fotos, textos e runs antigos não mudam de lugar.

## Comportamento

### Arquivar (manual)

Ação `arquivar` no detalhe de uma campanha não arquivada. Sai do rodízio na hora (`ready` / `ready_on` exigem `archived_at IS NULL`).

### Vencimento automático

Se `valid_until` está preenchido, o dia corrente é **depois** de `valid_until`, e `archived_at` ainda é `NULL` → arquiva.

Roda em dois pontos:

1. Ao abrir `/campanhas` (antes de montar as listas).
2. No ciclo de envio, **antes** de montar o rodízio / disparos fixos — não depende do painel aberto.

Campanhas já arquivadas não são tocadas de novo.

### Listas

- **Ativas:** `archived_at IS NULL` (ordenadas por `position`, como hoje).
- **Arquivo:** `archived_at IS NOT NULL` (mais recentes primeiro, ou por `archived_at` desc).

Pill “Vencida” some da lista de ativas: vencida já foi pro arquivo. Não há campo de “motivo do arquivo”. Na aba Arquivo, se `valid_until` estiver no passado, a UI pode mostrar um rótulo discreto “vencida”; caso contrário, nada (arquivo manual).

### Rodízio, convites e fila

Só entram campanhas **não arquivadas** e prontas (`ready_on`), igual às regras atuais de `active` + fotos/textos + `valid_until`. Arquivada nunca é escolhida, mesmo que alguém force `active = 1` no banco.

### Restaurar

Ação `restaurar`: limpa `archived_at`, mantém `active = 0`. Usuário revisa agenda/conteúdo e **ativa**.

Se `valid_until` ainda estiver no passado: restauração ok, mas não entra no rodízio até ajustar a data (ou o próximo check de vencimento arquiva de novo se alguém ativar sem corrigir — ao ativar com data vencida, o painel deve recusar ou o auto-arquivo imediato devolve ao arquivo; preferência: ao **ativar**, se `valid_until` < hoje, recusar com mensagem pedindo nova data).

### Apagar de vez

Ação `apagar` só aceita se `archived_at IS NOT NULL`. Remove registro (CASCADE em fotos/textos conforme schema) e a pasta `data/campaigns/{id}/`, como o delete atual. UI pede confirmação. Tentar apagar campanha ativa → recusado.

### Ativar

Continua existindo no detalhe de campanha **não arquivada** (e após restaurar). Some o botão **Desativar**; para tirar do rodízio sem apagar, usa **Arquivar**.

## UI

### `/campanhas`

- Abas: **Ativas** | **Arquivo**. Default = Ativas. Query `?aba=arquivo` (ou equivalente) para deep link.
- Aba Arquivo visualmente mais discreta (peso/opacidade menores).
- Form “Nova campanha” só na aba Ativas.
- Linha do arquivo: nome, data de arquivo, link para detalhe (sem ↑/↓).

### Detalhe `/campanhas/{id}`

**Não arquivada:** renomear, agenda (`fixed_clock` + `valid_until`), fotos, textos, **Ativar** (se inativa), **Arquivar**. Sem Apagar, sem Desativar.

**Arquivada:** consulta e edição leve (útil ajustar `valid_until` antes de restaurar), **Restaurar**, **Apagar de vez** (confirmação). Não sobe/desce na ordem do rodízio.

## Arquitetura

| Peça | Mudança |
| --- | --- |
| `campaign_store.py` | Coluna `archived_at`; `archive` / `restore`; `list_active` / `list_archived`; `delete` só se arquivada; `ready*` ignora arquivadas; `archive_expired(day)` |
| `campaign_rules.py` | Helper de elegibilidade a arquivo por `valid_until` + dia |
| `campaign_panel.py` | Ações `arquivar`, `restaurar`; `apagar` gated; remove `desativar`; ativar valida data |
| `campaign_pages.py` | Abas Ativas/Arquivo; botões conforme estado |
| Ciclo de envio (`send_cycle` / camada de campanha) | Chama `archive_expired` antes do rodízio |

## Erros

- Id inexistente em arquivar/restaurar/apagar/ativar → erro claro no painel.
- Apagar não arquivada → recusado.
- Arquivar já arquivada / restaurar não arquivada → no-op ou mensagem curta.
- Ativar com `valid_until` vencida → recusado com pedido de nova data.

## Testes

- Migração adiciona `archived_at` sem quebrar banco existente.
- Arquivar manual: `archived_at` set, `active=0`, some de `ready_*`.
- `archive_expired`: só as vencidas não arquivadas.
- Restaurar: limpa `archived_at`, `active` permanece 0.
- Apagar só com arquivo; pasta de fotos removida.
- Rodízio / `ready_on` ignora arquivadas.
- Ativar com data vencida falha.
- Listas das abas filtram corretamente.

## Critérios de pronto

1. `/campanhas` abre em Ativas; Arquivo acessível e discreto.
2. Arquivar tira da lista ativa e do rodízio.
3. Campanha com `valid_until` passado vai sozinha pro arquivo (painel e ciclo de envio).
4. No arquivo: restaurar e apagar de vez com confirmação.
5. Não há mais Desativar; apagar não aparece nas ativas.
