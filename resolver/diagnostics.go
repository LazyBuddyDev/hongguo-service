package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"net"
	"reflect"
	"syscall"
)

// Only types, categories and numbers cross the helper boundary.
func networkDiagnostic(err error) map[string]any {
	detail := map[string]any{"network_kind": "transport"}
	var dns *net.DNSError
	var certificate *tls.CertificateVerificationError
	var unknown x509.UnknownAuthorityError
	var record tls.RecordHeaderError
	var timeout net.Error
	switch {
	case errors.As(err, &dns):
		detail["network_kind"] = "dns"
	case errors.As(err, &certificate), errors.As(err, &unknown):
		detail["network_kind"] = "tls_certificate"
	case errors.As(err, &record):
		detail["network_kind"] = "tls"
	case errors.Is(err, context.DeadlineExceeded):
		detail["network_kind"] = "timeout"
	case errors.As(err, &timeout) && timeout.Timeout():
		detail["network_kind"] = "timeout"
	case errors.Is(err, syscall.ECONNRESET):
		detail["network_kind"] = "connection_reset"
	case errors.Is(err, syscall.ECONNREFUSED):
		detail["network_kind"] = "connection_refused"
	}
	for errors.Unwrap(err) != nil {
		err = errors.Unwrap(err)
	}
	typ := reflect.TypeOf(err)
	if typ.Kind() == reflect.Pointer {
		typ = typ.Elem()
	}
	detail["cause_type"] = typ.Name()
	var number syscall.Errno
	if errors.As(err, &number) {
		detail["os_errno"] = uint64(number)
	}
	return detail
}
