// A minimal KV block allocator with reference counting and copy-on-write.
struct Block { int ref = 0; int filled = 0; };        // filled: tokens used in block

class BlockAllocator {
    std::vector<Block> blocks_;
    std::vector<int>   free_;
public:
    explicit BlockAllocator(int n) : blocks_(n) {
        for (int i = n - 1; i >= 0; --i) free_.push_back(i);
    }
    int alloc() {
        if (free_.empty()) return -1;                   // caller must preempt a sequence
        int b = free_.back(); free_.pop_back();
        blocks_[b] = {1, 0};
        return b;
    }
    void share(int b)   { ++blocks_[b].ref; }           // a new sequence reuses a prefix block
    void release(int b) { if (--blocks_[b].ref == 0) free_.push_back(b); }

    // Before appending a token to a sequence's last block: if that block is
    // shared, copy it first so the other sequences keep their own view.
    int writable(int b, const std::function<void(int, int)>& copy_kv) {
        if (blocks_[b].ref == 1) return b;
        int nb = alloc();
        if (nb < 0) return -1;
        copy_kv(b, nb);                                 // device-side copy of K and V
        blocks_[nb].filled = blocks_[b].filled;
        release(b);
        return nb;
    }
    int free_blocks() const { return static_cast<int>(free_.size()); }
};

struct Sequence {
    std::vector<int> table;                             // logical block -> physical block
    int length = 0;
};
