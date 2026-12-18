#!/bin/sh
# usage: fill-install.sh <run-id> <artifact-name-prefix> <tag>   (run inside a clone, on branch claude/g-kb-accept)
set -e
id=$(gh api repos/Eysn0130/FundsTrace/actions/runs/$1/artifacts -q ".artifacts[]|select(.name|startswith(\"$2\"))|.id" | head -1)
u=$(curl -sS -o /dev/null -w '%{redirect_url}' -H "Authorization: Bearer $(gh auth token)" https://api.github.com/repos/Eysn0130/FundsTrace/actions/artifacts/$id/zip)
sed -e "s|__URL__|$u|" -e "s|__TAG__|$3|" g-kb/install-default.tmpl.ps1 > g-kb/inst.ps1
git add g-kb/inst.ps1 && git commit -qm "Evidence only: install script" && git push -q
echo "artifact $id ready; link valid ~10 min"
