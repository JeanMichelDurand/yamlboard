-- YOUR LOG: the files to read, as a pattern or a list of them. A relative path starts from the folder yamlboard is started
-- in, as `--log-dir` does. The rotated files (yamlboard.log.1 ...) must be in it. Several replicas, each its folder:
--   ['/var/log/board-1/yamlboard*.log*', '/var/log/board-2/yamlboard*.log*']
-- A file whose name holds `export`, `send` or `dev` is that command's, not the board's: keep those names.
'logs/yamlboard*.log*'
