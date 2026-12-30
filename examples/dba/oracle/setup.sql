-- The account of the DBA pack, with the least it needs. Run it as SYS (only SYS can grant the V_$ views), in the
-- database, or in the pluggable database, that you follow:
--   sqlplus sys@//db.internal:1521/ORCLPDB1 as sysdba @setup.sql
-- It asks for the account's password. Nothing here needs the Diagnostics or the Tuning Pack.

set verify off
accept password char prompt "Password for yamlboard_dba: " hide
create user yamlboard_dba identified by "&password";
grant create session to yamlboard_dba;

-- READ, not SELECT: the account cannot lock a row with SELECT FOR UPDATE. No right on any table of yours.
grant read on sys.gv_$session to yamlboard_dba;
grant read on sys.gv_$sesstat to yamlboard_dba;
grant read on sys.v_$statname to yamlboard_dba;
grant read on sys.gv_$sqlstats to yamlboard_dba;
grant read on sys.gv_$transaction to yamlboard_dba;
grant read on sys.gv_$locked_object to yamlboard_dba;
grant read on sys.gv_$osstat to yamlboard_dba;
grant read on sys.gv_$sys_time_model to yamlboard_dba;
grant read on sys.gv_$sysstat to yamlboard_dba;
grant read on sys.gv_$instance to yamlboard_dba;
grant read on sys.v_$log_history to yamlboard_dba;
grant read on sys.v_$rman_backup_job_details to yamlboard_dba;
grant read on sys.dba_users to yamlboard_dba;
grant read on sys.dba_objects to yamlboard_dba;
grant read on sys.dba_tables to yamlboard_dba;
grant read on sys.dba_segments to yamlboard_dba;
grant read on sys.dba_lobs to yamlboard_dba;
grant read on sys.dba_indexes to yamlboard_dba;
grant read on sys.dba_ind_columns to yamlboard_dba;
grant read on sys.dba_ind_partitions to yamlboard_dba;
grant read on sys.dba_ind_subpartitions to yamlboard_dba;
grant read on sys.dba_index_usage to yamlboard_dba;
grant read on sys.dba_constraints to yamlboard_dba;
grant read on sys.dba_cons_columns to yamlboard_dba;
grant read on sys.dba_tab_statistics to yamlboard_dba;
grant read on sys.dba_tab_modifications to yamlboard_dba;
grant read on sys.dba_tablespaces to yamlboard_dba;
grant read on sys.dba_data_files to yamlboard_dba;
grant read on sys.dba_free_space to yamlboard_dba;
grant read on sys.dba_temp_files to yamlboard_dba;
grant read on sys.dba_temp_free_space to yamlboard_dba;
grant read on sys.dba_2pc_pending to yamlboard_dba;
