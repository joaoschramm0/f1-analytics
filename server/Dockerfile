FROM golang:1.25-alpine AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY server/main.go server/main.go
COPY server/app/ server/app/
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/f1-analytics ./server

FROM alpine:3.21
RUN apk add --no-cache ca-certificates
WORKDIR /app
COPY --from=build /out/f1-analytics /app/f1-analytics
COPY frontend/ /app/frontend/
ENV FRONTEND_DIR=/app/frontend PORT=8080
EXPOSE 8080
USER 65532:65532
ENTRYPOINT ["/app/f1-analytics"]
