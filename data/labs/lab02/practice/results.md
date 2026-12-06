# Lab 2 Practice Results

## Measured Statistics

- LRU | short_trace | hits: 1, misses: 5, hit_ratio: 0.1667
- LRU | hot_and_scan | hits: 2, misses: 7, hit_ratio: 0.2222
- Clock | short_trace | hits: 2, misses: 4, hit_ratio: 0.3333
- Clock | hot_and_scan | hits: 3, misses: 6, hit_ratio: 0.3333

## Persistence Verification

Persistence verification: True

## Test Output

```
....
----------------------------------------------------------------------
Ran 4 tests in 0.001s

OK
```

## Questions

1. How does LRU choose a victim, and how does Clock use its reference bits?
LRU evicts the frame accessed least recently. Clock checks reference bits with a circular hand: if 1, sets to 0 and advances; if 0, selects that frame as victim.

2. Can a pinned frame be evicted?
No.

3. Why must a modified page be marked dirty?
To ensure changes in memory are written to disk before the frame is evicted or reused, preventing data loss.

4. Which columns does each average function read?
`average_gpa_row` reads all row columns (id, name, gpa). `average_gpa_column` reads only the gpa column.
