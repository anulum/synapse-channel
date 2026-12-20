The event store's journal instance record is read exactly as stored: a floor that is
not a non-negative integer (for example 17.5, which was read as 17), an instance that
is not 32 lower-case hexadecimal digits, or a floor without an instance is refused
instead of being converted.
