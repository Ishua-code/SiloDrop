#!/bin/sh
# Runs INSIDE the scanner image, against the real ClamAV and the baked-in signatures.
# The EICAR test string is built at run time from two halves, so the full string
# never sits in a file on a developer machine (antivirus would flag it).
set -u
fail=0

echo "== ClamAV version =="
clamscan --version || fail=1

A='X5O!P%@AP[4\PZX54(P^)7CC)7}$'
B='EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*'
printf '%s%s' "$A" "$B" > /tmp/infected.txt
printf 'hello\n' > /tmp/clean.txt

clamscan /tmp/clean.txt > /tmp/clean.out 2>&1
code=$?
echo "clean file exit code: $code (expected 0)"
[ "$code" -eq 0 ] || { echo "FAIL: a clean file must exit 0"; fail=1; }

clamscan /tmp/infected.txt > /tmp/infected.out 2>&1
code=$?
echo "EICAR exit code: $code (expected 1)"
[ "$code" -eq 1 ] || { echo "FAIL: the EICAR file must exit 1"; fail=1; }
grep -q "Eicar-Test-Signature FOUND" /tmp/infected.out || { echo "FAIL: signature name not reported"; fail=1; }

clamscan /tmp/does-not-exist.txt > /dev/null 2>&1
code=$?
echo "missing file exit code: $code (expected 2)"
[ "$code" -eq 2 ] || { echo "FAIL: a missing file must exit 2"; fail=1; }

if [ "$fail" -eq 0 ]; then echo "ALL CONTAINER CHECKS PASSED"; fi
exit "$fail"
