FROM golang:1.25-alpine AS build
WORKDIR /src
COPY server/go.mod server/go.sum ./
RUN go mod download
COPY server/*.go server/*.sql ./
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/f1-analytics .

FROM alpine:3.21
RUN apk add --no-cache ca-certificates
WORKDIR /app
COPY --from=build /out/f1-analytics /app/f1-analytics
COPY frontend/ /app/frontend/
ENV FRONTEND_DIR=/app/frontend PORT=8080
EXPOSE 8080
USER 65532:65532
ENTRYPOINT ["/app/f1-analytics"]
