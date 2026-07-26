# Shopee RDS live-test slow query validation

Release ticket:

https://confluence.shopee.io/pages/viewpage.action?pageId=3181828038

Target site:

https://space.test.shopee.io/console/rdslivetest/livetest/database-details/5231404?current=1&pageSize=10&tab=logical&name=0724&env=live&activeTab=slow-query

The first real-platform validation focuses on safe smoke checks:

- verify that the target URL points to the expected Shopee Space RDS database detail page;
- verify that the environment is `live`;
- verify that the selected active tab is `slow-query`;
- verify that the Confluence ticket and target page are reachable or protected by authentication;
- mark authenticated business assertions as handoff until a logged-in UI adapter is connected.

