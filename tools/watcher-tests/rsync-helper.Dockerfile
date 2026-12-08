FROM alpine:3.22
RUN apk add --no-cache rsync
ENTRYPOINT ["sleep", "infinity"]
