#!/bin/bash
# uso: corre.sh INICIO FIM [INICIO FIM ...]: fatias em paralelo, cada uma com timeout e prlimit
cd /tmp/luna-r4/wt || exit 2
while [ $# -ge 2 ]; do
  a=$1; b=$2; shift 2
  ( timeout 590 prlimit --as=8000000000 /home/elromeu/ai/.venv/bin/python experiments/sqli-2026-10-16/corre_mut.py $(seq $a $b) \
      > /tmp/luna-r4/bat/b-$a.txt 2>&1; echo "rc=$?" >> /tmp/luna-r4/bat/b-$a.txt ) &
done
wait
