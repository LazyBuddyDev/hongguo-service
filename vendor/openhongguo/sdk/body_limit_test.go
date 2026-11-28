package sdk

import (
	"bytes"
	"compress/gzip"
	"errors"
	"strings"
	"testing"
)

func TestDecodeBodyRejectsOversizeInsteadOfAcceptingTruncatedJSON(t *testing.T) {
	for _, encoding := range []string{"", "gzip"} {
		t.Run(encoding, func(t *testing.T) {
			exact := []byte(strings.Repeat(" ", (8<<20)-2) + "{}")
			for _, oversized := range []bool{false, true} {
				raw := append([]byte(nil), exact...)
				if oversized {
					raw = append(raw, []byte("PRIVATE_TRAILING_DATA")...)
				}
				if encoding == "gzip" {
					var compressed bytes.Buffer
					w := gzip.NewWriter(&compressed)
					_, _ = w.Write(raw)
					_ = w.Close()
					raw = compressed.Bytes()
				}
				result, err := decodeBody(&Response{Body: raw, Headers: map[string]string{"Content-Encoding": encoding}})
				if oversized {
					if !errors.Is(err, ErrTransport) {
						t.Fatalf("oversized response must fail, got len=%d error=%v", len(result), err)
					}
				} else if err != nil || !bytes.Equal(result, exact) {
					t.Fatalf("exact limit failed: %v", err)
				}
			}
		})
	}
}
