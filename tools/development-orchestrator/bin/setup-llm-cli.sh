#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
# A release copy owns no .orchestrator/, so resolve the checkout that does, the
# same way run-supervisor.sh does.
GIT_COMMON_DIR="$(git -C "$ROOT_DIR" rev-parse --path-format=absolute --git-common-dir 2>/dev/null || true)"
if [[ -n "${ORCH_STATUS_ROOT:-}" ]]; then
  STATUS_ROOT="$ORCH_STATUS_ROOT"
elif [[ "$GIT_COMMON_DIR" == */.git ]]; then
  STATUS_ROOT="${GIT_COMMON_DIR%/.git}"
else
  STATUS_ROOT="$ROOT_DIR"
fi
export ORCH_STATUS_ROOT="$STATUS_ROOT"
cd "$STATUS_ROOT"

# The bridge path is a template. bind_approval_release (provider_permissions.py)
# replaces it, per worker, with the release the dispatcher is running, so this
# must not name a release.
cat > "$STATUS_ROOT/.orchestrator/claude-approval-broker.mcp.json" <<EOF
{
  "mcpServers": {
    "orchestrator_approval_broker": {
      "command": "python3",
      "args": [
        "$STATUS_ROOT/tools/development-orchestrator/claude_permission_prompt_mcp.py",
        "--config",
        "$STATUS_ROOT/.orchestrator/config.json"
      ],
      "env": {
        "PYTHONUNBUFFERED": "1"
      }
    }
  }
}
EOF

python3 "$ROOT_DIR/tools/development-orchestrator/sync_provider_permissions.py" --apply >/dev/null
bash "$ROOT_DIR/tools/development-orchestrator/bin/ai-status.sh" sync >/dev/null
FIRST_PROMPT="$(bash "$ROOT_DIR/tools/development-orchestrator/bin/ai-status.sh" prompt)"

cat <<EOF
LLM CLI setup applied for: $STATUS_ROOT

Next steps:
1. Start supervisor
   bash tools/development-orchestrator/bin/run-supervisor.sh --verbose

2. Start dashboard
   bash tools/development-orchestrator/bin/run-dashboard.sh

3. If you need a temporary public URL for the dashboard
   bash tools/development-orchestrator/bin/run-dashboard-tunnel.sh

4. In each LLM CLI, use this first prompt:
   $FIRST_PROMPT

5. As the repo gains project-specific architecture or backlog docs, update
   AI_COLLABORATION_GUIDE.md and ai-status.json canonical layers so the prompt
   stays aligned with the repo's real source of truth.
EOF
