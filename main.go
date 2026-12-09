package main

import (
	"embed"
	"io/fs"
	"log"

	"f1-analytics/server/app"
)

//go:embed frontend/index.html frontend/modules/*.js frontend/styles/*.css frontend/portraits/2026/*.webp
var embeddedFrontend embed.FS

func main() {
	frontend, err := fs.Sub(embeddedFrontend, "frontend")
	if err != nil {
		log.Fatal(err)
	}
	if err := app.Run(frontend); err != nil {
		log.Fatal(err)
	}
}
