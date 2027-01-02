ARG BUILDER
FROM ${BUILDER} AS build
COPY example.c /src/example.c
RUN cc -static -O2 -Wall -Werror -o /run-example /src/example.c

FROM scratch
COPY --from=build /run-example /opt/engine/run
USER 1000:1000
ENTRYPOINT ["/opt/engine/run"]
