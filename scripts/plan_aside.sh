#!/usr/bin/env bash
# A separate tree of the base branch to plan in, for /issue-pilot:plan --aside.
#
# /issue-pilot:plan normally gets onto the base branch by moving the one working
# tree (base_sync.sh), which is why it is refused while a run is open: the run
# lives on its own branch in that same tree.  --aside plans under the same rules
# -- the plan is read against the tip of origin/<base>, stamped with that
# commit, and the issue is created and committed on the base branch -- without
# touching the working tree at all: the code is read, and the issue written,
# in a detached `git worktree` of the base branch that is created for the plan
# and removed afterwards.
#
# The tree is detached on purpose.  One that had the base branch checked out by
# name would make `git checkout <base>` in the main tree fail ("already checked
# out") when /issue-pilot:pr lands the run.  It lives inside the git directory,
# so it is inside the project (no host asks for permission to leave it) and
# `git status` and the driver never see it.  There is one fixed path and so one
# tree at a time: plans are interactive and sequential.
#
# A repository with no remote has nothing to fetch: the local base branch is the
# reference, as in base_sync.sh.
#
#   plan_aside.sh create   create the tree at origin/<base>; print its path and
#                          the commit it is at (two lines on stdout)
#   plan_aside.sh remove   remove it; silent when there is none
set -euo pipefail

SCRIPTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG="$SCRIPTS/pilot_config.py"
SETTINGS=".issue-pilot.json"

tree="$(git rev-parse --absolute-git-dir)/issue-pilot/plan-tree"

registered() {
  git worktree list --porcelain | grep -Fxq "worktree $tree"
}

remove_tree() {
  if registered; then
    git worktree remove --force "$tree"
  elif [[ -d "$tree" ]]; then
    rm -rf "$tree"
  fi
  git worktree prune
}

# What a leftover tree holds that must not be thrown away: edits (an issue file
# that was never committed) or commits that no branch has (an issue whose push
# failed).  The copy of the settings file the script itself put there is not an
# edit.
leftover_report() {
  local dirty unpushed
  dirty="$(git -C "$tree" status --porcelain -uall -- . ":(exclude)$SETTINGS")"
  unpushed="$(git -C "$tree" log --oneline HEAD --not --branches --remotes)"
  if [[ -n "$dirty" ]]; then
    printf 'uncommitted changes:\n%s\n' "$(sed 's/^/    /' <<<"$dirty")"
  fi
  if [[ -n "$unpushed" ]]; then
    printf 'commits that are on no branch:\n%s\n' "$(sed 's/^/    /' <<<"$unpushed")"
  fi
}

create() {
  local base remote ref main_root
  base="$(python3 "$CONFIG" base-branch)"
  remote="$(python3 "$CONFIG" remote)"
  main_root="$(git rev-parse --show-toplevel)"

  # A tree whose directory is gone (deleted by hand) is still registered.
  git worktree prune
  if [[ -e "$tree" ]]; then
    local held=""
    if registered; then
      held="$(leftover_report)"
    else
      git worktree prune
      if [[ -e "$tree" ]]; then
        held="not a git worktree, and not removed because it was not made by this script"
      fi
    fi
    if [[ -n "$held" ]]; then
      cat >&2 <<MSG
error: a tree from an earlier plan is still at $tree and holds work that would be lost:

$(sed 's/^/  /' <<<"$held")

  It may be an issue that was written and never committed. Look at it, keep what
  you need, and then remove it:
    git worktree remove --force $tree
MSG
      exit 2
    fi
    remove_tree
  fi

  if [[ -z "$remote" ]]; then
    if ! git show-ref --verify --quiet "refs/heads/$base"; then
      echo "error: there is no branch $base here and no remote to get it from; set base_branch in $SETTINGS to a branch that exists." >&2
      exit 2
    fi
    # With a versioned local tracker the issue is a commit that has to land on
    # the base branch, and with no remote that means moving the local branch,
    # which cannot be done under a tree that has it checked out.
    if [[ "$(python3 "$CONFIG" get tracker)" == "local" ]]; then
      local probe rc=0
      probe="$(python3 "$CONFIG" get issues_dir)"
      probe="${probe%/}/.probe"
      git check-ignore -q -- "$probe" || rc=$?
      if (( rc == 1 )) && git worktree list --porcelain | grep -Fxq "branch refs/heads/$base"; then
        cat >&2 <<MSG
error: there is no remote and $base is checked out here, so the issue's commit could not be put on it from a separate tree.

  Plan without --aside: it works in this situation (it checks $base out and
  commits the issue on it).
MSG
        exit 2
      fi
    fi
    ref="refs/heads/$base"
    git worktree add --quiet --detach "$tree" "$ref"
  else
    git fetch --quiet origin "$base" || {
      echo "error: could not fetch origin/$base; issue-pilot reads the code from origin, not from whatever is checked out." >&2
      exit 1
    }
    ref="refs/remotes/origin/$base"
    git worktree add --quiet --detach "$tree" "$ref"
  fi

  # The settings file is usually not in git (init recommends keeping it out), so
  # a fresh tree has none, and everything run inside it reads its own root.  One
  # that the base branch does track comes with the tree and is left as it is.
  if [[ -f "$main_root/$SETTINGS" ]] && ! git -C "$tree" ls-files --error-unmatch "$SETTINGS" >/dev/null 2>&1; then
    cp "$main_root/$SETTINGS" "$tree/$SETTINGS"
  fi

  local sha
  sha="$(git -C "$tree" rev-parse HEAD)"
  if [[ -z "$remote" ]]; then
    echo "on $base at ${sha:0:7} (aside, in $tree; no remote: the local branch is the reference)" >&2
  else
    echo "on $base at ${sha:0:7} (aside, in $tree)" >&2
  fi
  echo "$tree"
  echo "$sha"
}

case "${1:-}" in
  create) create ;;
  remove) remove_tree ;;
  *)
    echo "usage: plan_aside.sh create|remove" >&2
    exit 64
    ;;
esac
