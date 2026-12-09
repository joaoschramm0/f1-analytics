package main

import (
	"log"

	"f1-analytics/server/app"
)

func main() {
	if err := app.Run(nil); err != nil {
		log.Fatal(err)
	}
}
