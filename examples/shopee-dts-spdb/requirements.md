# DTS supports SPDB migration

## Release ticket

- Ticket: SAI-11542
- Title: DTS 支持 SPDB 迁移功能提测
- Test date: 2026-05-07
- BE: Biao Xiao
- FE: N/A
- PM: Qingyuan Wu
- QA: Bin Qi
- Branch: `bugfix-support-spdb-issue`
- Image: `harbor.shopeemobile.com/dts/dts-transfer:bugfix-support-spdb-issue-260507-35946db`
- MR: DTS Transfer MR 553, MR 724

## Scope

DTS should support the following SPDB migration compatibility scenarios:

1. compressed columns;
2. no-primary-key tables;
3. column default expression `default(unix_timestamp())`;
4. `CREATE TABLE aa AS SELECT * FROM bb`;
5. datetime value `'0000-00-00 00:00:00'`;
6. functional index syntax `KEY idx_labels ((cast(labels as char(50) array)))`.

## Environment

- QA: `https://space.test.shopee.io/console/rds/job_management/sg/test`
- liveish: `https://space.shopee.io/dts/livetest/job_management/sg/live`
- live: `https://space.shopee.io/console/rds/job_management/sg/live`

## Entry criteria

- incremental unit-test coverage: 70%;
- unit-test success rate: 100%;
- smoke-test success rate: 100%;
- automation-test success rate: not provided;
- code scan: no Blocker/Critical bugs.

## Testing intent

Generate a DTS/SPDB-specific test plan and safe executable smoke tests. The generated tests
should not create migration jobs until an authenticated session and source/target database
variables are explicitly configured.
