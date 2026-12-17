#!/bin/sh
set -eu
: "${REDIS_PASSWORD:?Redis password is required}"
umask 077
mkdir -p /run/zhiju
password_hash=$(printf '%s' "$REDIS_PASSWORD" | sha256sum | cut -d ' ' -f 1)
printf 'user default on #%s ~* &* +@all\n' "$password_hash" > /run/zhiju/users.acl
cat > /run/zhiju/redis.conf <<'EOF'
bind 0.0.0.0
protected-mode yes
port 6379
aclfile /run/zhiju/users.acl
dir /data
appendonly yes
appendfsync everysec
save ""
maxmemory 256mb
maxmemory-policy noeviction
EOF
chown -R redis:redis /run/zhiju
unset REDIS_PASSWORD password_hash
exec /usr/local/bin/docker-entrypoint.sh redis-server /run/zhiju/redis.conf
