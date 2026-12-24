---
name: paper-agent-ssh
description: ペーパートレードのエージェントが動く VPS のユーザー（ptagent・ptagent2）への入り方。stock の鍵では入れない
metadata:
  type: reference
---

Azure VM からは `ssh stock-vps-ptagent`（口座 `claude-1`、`~/paper-trade-fund`）と `ssh stock-vps-ptagent2` で入る。どちらも鍵は `~/.ssh/ptagent_ed25519`。`stock-vps-new` の鍵（`newvps_ed25519`）では断られるが、鍵が無いのではない。

ユーザーを足すときは root で入らず、`deploy/agent_users` に 1 行足して PR をマージしてもらう（`deploy/README.md`「ペーパートレードのエージェント用のユーザー」）。

**エージェントの指示書や設定はユーザーのもの。** 直す前に聞く。
