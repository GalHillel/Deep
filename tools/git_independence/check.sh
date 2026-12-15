#!/usr/bin/env bash
# Git Independence: uses a built wheel of Deep on a computer without Git, against a
# Git server on another computer, and checks every process it starts.
#
#   python -m build && bash tools/git_independence/check.sh dist/*.whl
#
# Needs Docker. Two containers on a network without internet access: "git-server"
# has Git, the client has Python, ssh and the wheel.
set -euo pipefail
export MSYS_NO_PATHCONV=1
here=$(cd "$(dirname "$0")" && pwd)
wheel=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
name=deep-independence-$$
context=$(mktemp -d)
cleanup() {
    docker rm -f "$name-server" "$name-client" >/dev/null 2>&1 || true
    docker network rm "$name" >/dev/null 2>&1 || true
    docker volume rm "$name" >/dev/null 2>&1 || true
    rm -rf "$context"
}
trap cleanup EXIT

cp -r "$here/." "$context/" && mkdir "$context/dist" && cp "$wheel" "$context/dist/"
native() { if command -v cygpath >/dev/null; then cygpath -m "$1"; else echo "$1"; fi; }
docker build -q -t deep-independence-server -f "$(native "$context/server.Dockerfile")" "$(native "$context")"
docker build -q -t deep-independence-client -f "$(native "$context/client.Dockerfile")" "$(native "$context")"
docker network create --internal "$name" >/dev/null
docker volume create "$name" >/dev/null
docker run -d --name "$name-server" --network "$name" --network-alias git-server -v "$name:/shared" deep-independence-server >/dev/null
for _ in $(seq 60); do docker exec "$name-server" test -f /shared/ready 2>/dev/null && break; sleep 1; done
docker exec "$name-server" test -f /shared/ready || { docker logs "$name-server"; exit 1; }

docker run --name "$name-client" --network "$name" -v "$name:/shared" \
    -e DEEP_MONITOR=/tmp/monitor.log -e SSL_CERT_FILE=/shared/ca.pem -e DEEP_TOKEN=test-token -e DEEP_TOKEN_HOST=git-server \
    -e PYTHONUTF8=1 deep-independence-client bash -euc '
        mkdir -p ~/.ssh && cp /shared/known_hosts ~/.ssh/ && cp /shared/id_ed25519 ~/.ssh/ && chmod 600 ~/.ssh/id_ed25519
        strace -f -qq -s 300 -e trace=execve,execveat -o /tmp/exec.log python /check/scenario.py
        DEEP_MONITOR= python /check/report.py /tmp/exec.log /tmp/monitor.log'

echo "== the Git server checks what it received"
docker exec -u git "$name-server" bash -euc '
    for name in https ssh; do
        git -C /srv/git/$name.git fsck --full --strict
        for branch in main feature; do
            id=$(git -C /srv/git/$name.git rev-parse $branch)
            grep -q "\"$branch\": \"$id\"" /shared/client.json || { echo "$name $branch differs"; exit 1; }
        done
        echo "$name: $(git -C /srv/git/$name.git rev-list --all --count) commits, fsck --strict passed, same IDs as the client"
    done'
