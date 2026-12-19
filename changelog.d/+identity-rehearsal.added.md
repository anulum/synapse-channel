`synapse identity keygen --hybrid --dry-run` creates throwaway signing keys in a
new Linux scratch directory. Use `synapse identity bundle-digest` to check the
public bundle and `synapse identity destroy-dry-run` to unlink the files and
record what was removed. These commands never enrol a key.
