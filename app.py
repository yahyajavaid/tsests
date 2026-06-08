from flask import Flask, render_template, request, redirect, url_for, flash
import pyodbc

app = Flask(__name__)
app.secret_key = 'super-secret-retail-pos-key' # <-- Make sure this line is exactly here!


SERVER_NAME = '.'
DATABASE_NAME = 'MOBILESTOREDB'

def get_db_connection():
    conn_str = (
        f'DRIVER={{ODBC Driver 17 for SQL Server}};'
        f'SERVER={SERVER_NAME};'
        f'DATABASE={DATABASE_NAME};'
        f'Trusted_Connection=yes;'
    )
    return pyodbc.connect(conn_str)

@app.route('/', methods=['GET'])
def home_dashboard():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # 1. Capture filter parameters from the URL query string
        selected_brand = request.args.get('brand', '')
        stock_filter = request.args.get('stock', '')
        price_sort = request.args.get('sort_price', '')

        # 2. Base Query for Products
        query_products = "SELECT ProductID, Brand, Model, RAM_Storage, Price, Stock FROM Products WHERE 1=1"
        params = []

        # Filter by Brand
        if selected_brand:
            query_products += " AND Brand = ?"
            params.append(selected_brand)

        # Filter by Stock Level
        if stock_filter == 'low':
            query_products += " AND Stock <= 5"
        elif stock_filter == 'instock':
            query_products += " AND Stock > 5"
        elif stock_filter == 'outofstock':
            query_products += " AND Stock = 0"

        # Apply Dynamic Sorting Rules
        if price_sort == 'low_high':
            query_products += " ORDER BY Price ASC"
        elif price_sort == 'high_low':
            query_products += " ORDER BY Price DESC"
        else:
            query_products += " ORDER BY ProductID DESC" # Default sorting (newest first)

        # Execute filtered/sorted inventory query
        cursor.execute(query_products, params)
        product_rows = cursor.fetchall()
        
        products = []
        for row in product_rows:
            products.append({
                "id": row[0], "brand": row[1], "model": row[2], 
                "specs": row[3], "price": row[4], "stock": row[5]
            })

        # 3. Fetch Distinct Brands list for our dropdown filter dynamically
        cursor.execute("SELECT DISTINCT Brand FROM Products ORDER BY Brand ASC")
        unique_brands = [row[0] for row in cursor.fetchall()]

        # 4. Fetch Customer Purchase History (unchanged from last step)
        sales_history_query = """
            SELECT S.SalesID, C.CustomerName, C.PhoneNumber, P.Brand, P.Model, SD.Quantity, S.TotalAmount, S.SaleDate
            FROM Sales S
            JOIN Customers C ON S.CustomerID = C.CustomerID
            JOIN SalesDetails SD ON S.SalesID = SD.SalesID
            JOIN Products P ON SD.ProductID = P.ProductID
            ORDER BY S.SaleDate DESC
        """
        cursor.execute(sales_history_query)
        sales_rows = cursor.fetchall()
        
        sales_history = []
        for row in sales_rows:
            sales_history.append({
                "sales_id": row[0], "customer_name": row[1], "phone": row[2],
                "brand": row[3], "model": row[4], "quantity": row[5],
                "total_amount": row[6], "date": row[7].strftime('%d-%b-%Y %I:%M %p') if row[7] else "N/A"
            })
            
        cursor.close()
        conn.close()
        
        # Pass filter choices back to frontend to keep dropdowns sticky
        return render_template(
            'dashboard.html', 
            products=products, 
            sales_history=sales_history, 
            unique_brands=unique_brands,
            selected_brand=selected_brand,
            stock_filter=stock_filter,
            price_sort=price_sort
        )
        
    except Exception as e:
        return f"Database Error: {str(e)}", 500



@app.route('/add-product', methods=['POST'])
def add_product():
    try:
        brand = request.form['brand']
        model = request.form['model']
        specs = request.form['specs']
        price = int(request.form['price'])
        stock = int(request.form['stock'])
        
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("INSERT INTO Products (Brand, Model, RAM_Storage, Price, Stock) VALUES (?, ?, ?, ?, ?)", (brand, model, specs, price, stock))
        conn.commit()
        cursor.close()
        conn.close()
        return redirect(url_for('home_dashboard'))
    except Exception as e:
        return f"Failed to add data item: {str(e)}", 500

# 1. GET ROUTE: Show the separate Sales Terminal page
@app.route('/sales', methods=['GET'])
def sales_terminal():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT ProductID, Brand, Model, RAM_Storage, Price, Stock FROM Products")
        rows = cursor.fetchall()
        products = []
        for row in rows:
            products.append({"id": row[0], "brand": row[1], "model": row[2], "specs": row[3], "price": row[4], "stock": row[5]})
        cursor.close()
        conn.close()
        return render_template('sales.html', products=products)
    except Exception as e:
        return f"Database Error: {str(e)}", 500

# 2. POST ROUTE: Execute multi-table transaction and stock deduction
@app.route('/delete-sale/<int:sales_id>', methods=['POST'])
def delete_sale(sales_id):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Step A: Find out which items were bought inside this sale so we can restore stock
        cursor.execute("SELECT ProductID, Quantity FROM SalesDetails WHERE SalesID = ?", (sales_id,))
        items_sold = cursor.fetchall()
        
        # Step B: Loop through and ADD the stock back to the Products table
        for item in items_sold:
            product_id = item[0]
            qty_to_restore = item[1]
            cursor.execute(
                "UPDATE Products SET Stock = Stock + ? WHERE ProductID = ?",
                (qty_to_restore, product_id)
            )
            
        # Step C: Delete the main Sale row (ON DELETE CASCADE handles SalesDetails automatically!)
        cursor.execute("DELETE FROM Sales WHERE SalesID = ?", (sales_id,))
        
        conn.commit()
        cursor.close()
        conn.close()
        
        return redirect(url_for('home_dashboard'))
        
    except Exception as e:
        return f"Failed to revert transaction: {str(e)}", 500
@app.route('/process-sale', methods=['POST'])
def process_sale():
    conn = None
    try:
        cust_name = request.form['customer_name']
        cust_phone = request.form['customer_phone']
        product_id = int(request.form['product_id'])
        req_qty = int(request.form['quantity'])

        conn = get_db_connection()
        cursor = conn.cursor()

        # Step A: Verify if enough stock exists before creating an invoice
        cursor.execute("SELECT Price, Stock FROM Products WHERE ProductID = ?", (product_id,))
        product = cursor.fetchone()
        if not product:
            flash("Product not found!", "error")
            return redirect(url_for('sales_terminal'))
        
        unit_price, current_stock = product[0], product[1]

        if current_stock < req_qty:
            flash(f"Insufficient stock! Only {current_stock} pcs left.", "error")
            return redirect(url_for('sales_terminal'))

        total_bill = unit_price * req_qty

        # Step B: Insert/Fetch Customer Profile
        cursor.execute("SELECT CustomerID FROM Customers WHERE PhoneNumber = ?", (cust_phone,))
        customer = cursor.fetchone()
        if customer:
            customer_id = customer[0]
        else:
            cursor.execute("INSERT INTO Customers (CustomerName, PhoneNumber) OUTPUT INSERTED.CustomerID VALUES (?, ?)", (cust_name, cust_phone))
            customer_id = cursor.fetchone()[0]

        # Step C: Generate Main Invoice Record
        cursor.execute("INSERT INTO Sales (CustomerID, TotalAmount) OUTPUT INSERTED.SalesID VALUES (?, ?)", (customer_id, total_bill))
        sales_id = cursor.fetchone()[0]

        # Step D: Log Details to SalesDetails Junction table
        cursor.execute("INSERT INTO SalesDetails (SalesID, ProductID, Quantity, UnitPrice) VALUES (?, ?, ?, ?)", (sales_id, product_id, req_qty, unit_price))

        # Step E: Automatically Deduct Item Stock
        cursor.execute("UPDATE Products SET Stock = Stock - ? WHERE ProductID = ?", (req_qty, product_id))

        # Commit everything as a single complete transaction
        conn.commit()
        flash("Sale processed successfully! Stock updated.", "success")
        
    except Exception as e:
        if conn:
            conn.rollback()  # Undo everything if something crashes mid-way
        flash(f"Transaction failed: {str(e)}", "error")
    finally:
        if conn:
            conn.close()

    return redirect(url_for('sales_terminal'))

if __name__ == '__main__':
    app.run(debug=True)