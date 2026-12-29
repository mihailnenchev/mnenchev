#!/usr/bin/env bash
# Helpers for the bot workflows: one issue per bot as its public page, comments as notifications.
# GitHub e-mails the repository owner about new comments, so a comment is the alert.
# Needs GH_TOKEN and GITHUB_REPOSITORY. With NOTIFY_DRY=1 nothing is written; it prints what it would do.
set -euo pipefail
R="repos/${GITHUB_REPOSITORY}"

issue_number() { # title -> number of the open issue with exactly this title, or nothing
  gh api "$R/issues?state=open&per_page=100" --jq "[.[] | select(.pull_request == null and .title == \"$1\")][0].number // empty"
}

publish() { # title, body file: create the issue or replace its body; prints the number
  local n; n=$(issue_number "$1")
  if [ -n "${NOTIFY_DRY:-}" ]; then echo "would publish '$1' (${n:-new issue})" >&2; echo "${n:-0}"; return; fi
  if [ -z "$n" ]; then gh api "$R/issues" -f title="$1" -F body=@"$2" --jq .number
  else gh api -X PATCH "$R/issues/$n" -F body=@"$2" --jq .number; fi
}

comment() { # issue number, text
  if [ -n "${NOTIFY_DRY:-}" ] || [ "$1" = 0 ]; then echo "would comment on #$1: $2" >&2; return; fi
  gh api "$R/issues/$1/comments" -f body="$2" --jq .html_url
}

last_comment() { # issue number -> body of the newest comment
  [ "$1" = 0 ] && return
  gh api "$R/issues/$1/comments?per_page=100" --jq '.[-1].body // empty'
}

# An alarm is posted once, not on every run: while the newest comment is this alarm, stay quiet.
alarm() { # issue number, key, text
  case "$(last_comment "$1")" in *"<!-- alarm:$2 -->"*) echo "alarm $2 already raised" >&2 ;; *) comment "$1" "$3"$'\n\n'"<!-- alarm:$2 -->" ;; esac
}

all_clear() { # issue number, key, text: said once, after that alarm
  case "$(last_comment "$1")" in *"<!-- alarm:$2 -->"*) comment "$1" "$3" ;; esac
}

hours_since_success() { # workflow file -> whole hours since its last successful run (9999 if never)
  local t; t=$(gh api "$R/actions/workflows/$1/runs?status=success&per_page=1" --jq '.workflow_runs[0].updated_at // empty')
  [ -z "$t" ] && { echo 9999; return; }
  echo $(( ( $(date -u +%s) - $(date -u -d "$t" +%s) ) / 3600 ))
}

watch_other() { # issue number, workflow file, its name in Bulgarian, limit in hours
  local h; h=$(hours_since_success "$2")
  echo "$2: last success ${h}h ago (limit $4h)" >&2
  if [ "$h" -gt "$4" ]; then
    alarm "$1" "silent-$2" "⚠️ **$3: няма успешно пускане от ${h} часа.** Провери Actions: https://github.com/${GITHUB_REPOSITORY}/actions/workflows/$2"
  else
    all_clear "$1" "silent-$2" "✅ $3: отново има успешно пускане."
  fi
}
