# Keys and certificate are made for this run and shared through /shared.
set -e
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=git-server -addext subjectAltName=DNS:git-server \
    -keyout /server.key -out /shared/ca.pem 2>/dev/null
ssh-keygen -q -t ed25519 -N '' -f /shared/id_ed25519
cp /shared/id_ed25519.pub /home/git/.ssh/authorized_keys
for name in https ssh; do
    git init -q --bare -b main /srv/git/$name.git
    for option in http.receivepack uploadpack.allowFilter uploadpack.allowAnySHA1InWant; do
        git -C /srv/git/$name.git config $option true
    done
done
# History made by Git itself, to be read and continued by Deep.
git config --global user.name "Git User"
git config --global user.email git@example.com
git init -q -b main /tmp/seed
cd /tmp/seed
printf 'one\r\ntwo\r\n' > crlf.txt
head -c 300000 /dev/urandom > random.bin
echo 'echo hi' > run.sh && chmod +x run.sh
mkdir -p dir && echo text > "dir/שלום.txt" && ln -s dir/שלום.txt link
git add . && git commit -q -m "Made by Git"
git tag -a v1 -m "Version 1"
git checkout -q -b topic && echo topic > topic.txt && git add . && git commit -q -m "Topic by Git"
git checkout -q main && echo main > main.txt && git add . && git commit -q -m "Main by Git"
git merge -q -m "Merge by Git" topic
git gc -q
for name in https ssh; do git push -q /srv/git/$name.git main topic v1; done
chown -R git:git /srv/git /home/git
ssh-keyscan -q localhost >/dev/null 2>&1 || true
/usr/sbin/sshd
{ printf 'git-server '; cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub; } > /shared/known_hosts
chmod 644 /shared/* && chown git /server.key
touch /shared/ready
exec setpriv --reuid=git --regid=git --init-groups env HOME=/home/git python3 /server.py
