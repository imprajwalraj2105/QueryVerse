"""Ready-made questions for the demo databases. They work without an AI key."""
import json
from datetime import datetime, timedelta


def _mongo(**q):
    return json.dumps(q)


def for_source(id):
    since = (datetime.now() - timedelta(days=90)).strftime("%Y-%m-%dT00:00:00Z")
    return {
        "demo_sql": [
            ("Who are the top 5 customers by total spend?",
             "SELECT c.name, c.city, SUM(i.quantity * i.unit_price) AS total_spend FROM customers AS c "
             "JOIN orders AS o ON o.customer_id = c.id JOIN order_items AS i ON i.order_id = o.id "
             "GROUP BY c.id, c.name, c.city ORDER BY total_spend DESC LIMIT 5",
             "Adds up everything each customer ordered and keeps the five highest."),
            ("How many orders are in each status from the last 90 days?",
             "SELECT status, COUNT(*) AS orders FROM orders WHERE order_date >= DATE('now', '-90 day') "
             "GROUP BY status ORDER BY orders DESC",
             "Counts orders placed in the last 90 days, grouped by status."),
            ("Mark order 3 as delivered", "UPDATE orders SET status = 'delivered' WHERE id = 3",
             "Sets the status of order 3 to delivered."),
            ("Delete all cancelled orders", "DELETE FROM orders WHERE LOWER(status) = 'cancelled'",
             "Removes every order whose status is cancelled."),
        ],
        "demo_mongo": [
            ("Who are the top 5 customers by total spend?",
             _mongo(operation="aggregate", collection="orders", pipeline=[
                 {"$group": {"_id": "$customer_id", "total_spend": {"$sum": "$total"}}},
                 {"$sort": {"total_spend": -1}}, {"$limit": 5},
                 {"$lookup": {"from": "customers", "localField": "_id", "foreignField": "_id", "as": "customer"}},
                 {"$unwind": "$customer"},
                 {"$project": {"_id": 0, "name": "$customer.name", "total_spend": 1}}]),
             "Adds up each customer's orders and keeps the five highest."),
            ("How many orders are in each status from the last 90 days?",
             _mongo(operation="aggregate", collection="orders", pipeline=[
                 {"$match": {"order_date": {"$gte": {"$date": since}}}},
                 {"$group": {"_id": "$status", "orders": {"$sum": 1}}},
                 {"$sort": {"orders": -1}}, {"$project": {"_id": 0, "status": "$_id", "orders": 1}}]),
             "Counts orders placed in the last 90 days, grouped by status."),
            ("Mark order 3 as delivered",
             _mongo(operation="update_one", collection="orders", filter={"_id": 3},
                    update={"$set": {"status": "delivered"}}), "Sets the status of order 3 to delivered."),
            ("Delete all cancelled orders",
             _mongo(operation="delete_many", collection="orders", filter={"status": "cancelled"}),
             "Removes every order whose status is cancelled."),
        ],
    }.get(id, [])
