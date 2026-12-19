`synapse identity destroy-dry-run` can resume after a process stops between
linking the initial cleanup plan and removing its temporary name. The command
checks that both names refer to the same file before removing the temporary name.
