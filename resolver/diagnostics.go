package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"math"
	"net"
	"reflect"
	"syscall"

	"github.com/beilunyang/openhongguo/sdk"
)

var errInvalidAccountResponse = errors.New("invalid_account_response")

func (t *transport) diagnostic(err error) map[string]any {
	detail := map[string]any{"stage": t.stage, "http_status": t.status, "body_bytes": t.bytes,
		"body_read_ok": t.readOK, "response_meta": t.responseMeta, "source_host": t.sourceHost}
	for key, value := range t.network {
		detail[key] = value
	}
	var code *sdk.CodeError
	var api *sdk.APIError
	switch {
	case errors.As(err, &code):
		detail["upstream_kind"] = code.Kind.String()
		if code.Code != 0 && code.Code >= math.MinInt32 && code.Code <= math.MaxInt32 {
			detail["upstream_business_code"] = code.Code
		}
	case errors.Is(err, sdk.ErrAuthenticationRequired):
		detail["upstream_kind"] = "auth"
	case errors.Is(err, sdk.ErrRateLimited):
		detail["upstream_kind"] = "rate_limited"
	case errors.As(err, &api):
		detail["upstream_kind"] = "http"
	case errors.Is(err, sdk.ErrAnonymousLimited):
		detail["upstream_kind"] = "empty_response"
	case errors.Is(err, errInvalidAccountResponse):
		detail["upstream_kind"] = "invalid_response"
	}
	return detail
}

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
