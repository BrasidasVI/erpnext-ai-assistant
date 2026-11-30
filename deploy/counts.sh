#!/usr/bin/env bash
# How many of each record a site has, to compare a restored backup with what was backed up.
. "$(dirname "$0")/common.sh"
query=""
for type in Customer Lead Quotation Item User File Dictation "Quote Draft" "Dictation Task" Comment; do
	query+="${query:+ union all }select '$type', count(*) from \`tab$type\`"
done
out=$(docker compose exec -T backend bench --site "$1" mariadb --skip-column-names --execute "$query")
[ "$(wc -l <<<"$out")" -ge 10 ] || die "Could not count the records of $1"
echo "$out"
