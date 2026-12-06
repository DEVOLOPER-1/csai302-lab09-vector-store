class BufferPoolManager:
    """Keeps a fixed number of pages in memory (frames) on top of a disk manager.




initialized by pool size and specific replacer algorithm that will be responsible for eviction , pool size used to allocate no. of frames in which some pages will be stored in memory, and replacer evict when pool is full

fetch page tries to return the page from the pool by it's id , else freeing a frame for it and wiriting it into the replacer.


the get free frame makes the evacuation by the replacer and disflag it as dirty

unpin page try to remove the dirty flag so it can evict it of buffer in next round

flush all writes all dirty frames to disk and disflag it as dirty

hit ratio calculates hits divided by total requests or return zero if empty
    """
