# Hermes pool balance

Um cron de 10 em 10 minutos que reordena as contas de um provedor no Hermes
(Claude, ChatGPT/Codex) para gastar primeiro a cota que vai vencer sem uso.

## O problema

Com a estratégia padrão (`fill_first`) o Hermes usa a conta #1 até ela esgotar.
Se a #1 só reseta daqui a cinco dias e a #2 reseta amanhã com 30 % sobrando,
esses 30 % somem no reset. A ordem fixa desperdiça cota.

## O que o script faz

A cada rodada, para cada provedor com duas contas ou mais:

- lê o uso real de cada conta na API de uso do provedor (janela de 5 h e semanal);
- manda para o fim a conta morta, desativada, em cooldown, travada, com a janela
  de 5 h em 85 % ou mais, ou a semanal em 95 % ou mais (a que libera antes fica
  antes);
- ordena as demais por urgência: cota semanal que sobra dividida pelas horas até
  o reset. Quem perde mais por hora parada vai na frente;
- histerese: a conta da frente só sai se outra estiver mais de 15 % mais urgente,
  para não trocar a cada rodada por diferença mínima;
- grava a ordem com o `move_entry` do próprio pool (o mesmo do
  `hermes auth priority`) e a última decisão em `state/pool-balance.json`.

Conforme a conta da frente é usada, a urgência dela cai e a próxima assume: as
contas tendem a chegar perto de 100 % cada uma no seu reset.

Cada chat novo lê o pool do disco ao nascer e começa na conta da frente.
Conversas já abertas continuam na conta delas, sem perder o cache de prompt.

Não renova token (isso é do `oauth-keepalive`/`hermes-link`). Silencioso no cron.

## Instalar

```bash
python pool_balance.py --dry-run          # mostra a decisão sem gravar
python pool_balance.py --install          # copia para HERMES_HOME/scripts e cria o cron (every 10m)
```

## Limite conhecido

Um processo do Hermes aberto há muito tempo (gateway, desktop) que grava o pool
(conta esgotada, renovação) regrava a ordem antiga que tinha na memória. A rodada
seguinte, em até 10 minutos, corrige.
