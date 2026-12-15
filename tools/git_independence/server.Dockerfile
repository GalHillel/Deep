# The other side: a server with the real Git, reachable over SSH and HTTPS.
FROM debian:stable-slim
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends git openssh-server openssl python3 >/dev/null
RUN useradd -m -s /bin/bash git && mkdir -p /run/sshd /srv/git /home/git/.ssh
COPY server.py server.sh /
CMD ["bash", "/server.sh"]
