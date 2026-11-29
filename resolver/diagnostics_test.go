package main

import (
	"encoding/json"
	"net"
	"net/url"
	"strings"
	"testing"
)

func TestNetworkDiagnosticDoesNotExposeErrorText(t *testing.T) {
	detail := networkDiagnostic(&url.Error{Op: "Get", URL: "https://safe.example/?SECRET", Err: &net.DNSError{Err: "SECRET", Name: "SECRET"}})
	if detail["network_kind"] != "dns" {
		t.Fatalf("missing DNS classification: %v", detail)
	}
	wire, _ := json.Marshal(detail)
	if strings.Contains(string(wire), "SECRET") {
		t.Fatal("leaked exception text")
	}
}
