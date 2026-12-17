package tools

import (
	"bytes"
	"fmt"
	"io"
	"os"
	"strings"
	"unicode/utf8"

	"github.com/xuri/excelize/v2"
)

var oleCompoundHeader = []byte{0xD0, 0xCF, 0x11, 0xE0, 0xA1, 0xB1, 0x1A, 0xE1}

// prepareExcelForDuckDB returns a path DuckDB's read_xlsx can open.
// A legacy OLE workbook is converted to a temporary .xlsx; the cleanup
// function removes that file. Anything else, including a .xls that is
// really a renamed .xlsx, is returned unchanged.
func prepareExcelForDuckDB(filename string) (string, func(), error) {
	noop := func() {}
	ole, err := isOLECompoundFile(filename)
	if err != nil {
		return "", noop, err
	}
	if !ole {
		return filename, noop, nil
	}
	converted, err := convertLegacyXLSToXLSX(filename)
	if err != nil {
		return "", noop, err
	}
	cleanup := func() {
		_ = os.Remove(converted)
	}
	return converted, cleanup, nil
}

func isOLECompoundFile(filename string) (bool, error) {
	f, err := os.Open(filename)
	if err != nil {
		return false, err
	}
	defer func() { _ = f.Close() }()
	header := make([]byte, len(oleCompoundHeader))
	if _, err := io.ReadFull(f, header); err != nil {
		if err == io.EOF || err == io.ErrUnexpectedEOF {
			return false, nil
		}
		return false, err
	}
	return bytes.Equal(header, oleCompoundHeader), nil
}

// FundsTrace build: legacy OLE .xls conversion is excluded so that the GPL-3.0
// xlsReader module is not linked. FundsTrace converts Office files itself.
func convertLegacyXLSToXLSX(filename string) (string, error) {
	_ = excelize.NewFile
	return "", fmt.Errorf("legacy .xls workbooks are not supported in this build")
}

func uniqueExcelSheetName(name string, index int, used map[string]struct{}) string {
	name = strings.Map(func(r rune) rune {
		switch r {
		case ':', '\\', '/', '?', '*', '[', ']':
			return '_'
		default:
			return r
		}
	}, strings.TrimSpace(name))
	if name == "" {
		name = fmt.Sprintf("Sheet%d", index+1)
	}
	name = trimRunes(name, 31)
	base := name
	for n := 2; ; n++ {
		if _, ok := used[name]; !ok {
			used[name] = struct{}{}
			return name
		}
		suffix := fmt.Sprintf("_%d", n)
		name = trimRunes(base, 31-utf8.RuneCountInString(suffix)) + suffix
	}
}

func trimRunes(s string, n int) string {
	if n <= 0 {
		return ""
	}
	runes := []rune(s)
	if len(runes) <= n {
		return s
	}
	return string(runes[:n])
}
