# Project Documentation

## 1. Project Title
**Tailor Booking: Cloud-Based Tailoring Appointment, Order Management and Delivery Scheduling System Using Flask and AWS**

---

## 2. Abstract
Tailor Booking is a full-stack, cloud-hosted web application designed for customers and tailoring businesses across India. Traditional tailoring relies heavily on walk-in visits, paper measurement registers, unconfirmed delivery dates, and cash-only settlements. This project digitizes the complete tailoring lifecycle using Python Flask for backend orchestration and Amazon Web Services (AWS) for scalable cloud infrastructure. Customers authenticate using `+91` Indian mobile numbers and OTPs delivered via Amazon SNS, discover nearby registered and external tailor shops using Google Maps and Google Places API (New), book non-overlapping appointment slots backed by DynamoDB conditional locking, save reusable garment measurements, upload reference design images securely to a private Amazon S3 bucket, approve tailor quotations, pay via Razorpay (UPI, PhonePe, Google Pay, Paytm, and UPI QR), track 10-stage stitching progress, download ReportLab PDF invoices, schedule doorstep delivery or shop pickup, and post verified reviews. Tailors manage services, slots, quotations, and orders, while an Administrator governs shop approvals, user suspensions, complaints, and review moderation.

---

## 3. Introduction
India's bespoke tailoring and boutique industry serves millions of customers every week for formal wear, ethnic wear, bridal attire, uniforms, and clothing alterations. Despite high smartphone and UPI adoption, local tailoring shops lack an accessible digital platform to manage appointments, garment specifications, and delivery commitments. Tailor Booking bridges this gap with a beginner-friendly, security-hardened Flask + AWS architecture deployed on Amazon EC2 in the Mumbai (`ap-south-1`) region.

---

## 4. Problem Statement
1. Customers struggle to discover reliable nearby tailors, compare starting prices, and know shop timings before visiting.
2. Paper-based appointment and measurement books lead to double bookings, lost measurements, and mismatched expectations.
3. Customers have no real-time visibility into stitching progress or transparent final quotations before payment.
4. Tailors lack automated reminder systems to notify customers about upcoming fittings or deliveries, leading to delayed pickups and disputes.

---

## 5. Project Objectives
- Implement passwordless Indian mobile (`+91`) OTP authentication using salted HMAC-SHA256 hashes and Amazon SNS.
- Provide location-aware tailor discovery using Google Maps JavaScript API and Google Places API (New) while strictly separating registered booking-enabled shops from external map listings.
- Prevent appointment double booking using atomic DynamoDB conditional updates.
- Enable reusable customer measurement profiles with immutable order-time snapshots.
- Store customer reference design photos privately in Amazon S3 using backend image binary validation and short-lived presigned URLs.
- Integrate Razorpay UPI/QR payments with server-side amount calculation, HMAC signature verification, and idempotent webhooks.
- Generate downloadable A4 PDF invoices using ReportLab and dispatch 24-hour delivery reminders via a Flask CLI cron job.

---

## 6. Project Scope
The system covers three role-separated portals (**Customer**, **Tailor**, and **Admin**) across India using **INR (`₹`)** currency and **Asia/Kolkata (IST)** timestamps. It supports both a **Development Mode** (for local laptop testing and college demonstrations) and a **Production Mode** (running on AWS EC2 with live DynamoDB, S3, SNS, Google Maps, and Razorpay).

---

## 7. Existing System & Disadvantages
### Existing System
Customers visit local tailor shops physically or call over the phone, write measurements in physical notebooks, share design photos over personal chat apps, pay cash or unrecorded transfers, and repeatedly call to check garment readiness.

### Disadvantages of Existing System
- No centralized online discovery, service catalog, or price transparency.
- Frequent slot clashes and long waiting times at shops.
- Risk of losing handwritten measurements or design references.
- No standardized 10-stage stitching progress tracking, automated SMS alerts, or formal PDF receipts.

---

## 8. Proposed System & Advantages
### Proposed System
A unified Flask web platform hosted on AWS EC2 with Amazon DynamoDB persistence, S3 private image storage, SNS SMS alerts, Google Maps discovery, Razorpay UPI checkout, and ReportLab PDF invoicing.

### Advantages
- **Zero Double Booking:** Conditional writes ensure two customers cannot reserve the same slot.
- **Data Privacy:** Reference photos live in a private S3 bucket accessible only via authorized presigned URLs.
- **Transparent Pricing & Tracking:** Customers approve final quotations before paying and monitor 10 stitching milestones.
- **Serverless Scalability:** DynamoDB on-demand tables scale automatically without managing database servers.

---

## 9. Hardware & Software Requirements
### Hardware Requirements
- **Development Laptop:** Dual-core CPU (Intel i3/Ryzen 3 or above), 4 GB RAM minimum (8 GB recommended), 2 GB free disk space, Internet connection.
- **Production Cloud Server:** AWS EC2 `t2.micro` or `t3.small` (1–2 vCPU, 1–2 GB RAM, 8–20 GB EBS gp3 storage).

### Software Requirements
- **Operating System:** Windows 10/11 (local development) or Ubuntu 22.04/24.04 LTS / Amazon Linux 2023 (EC2 production).
- **Backend:** Python 3.10+, Flask 3.x, Boto3, Botocore, Razorpay Python SDK, ReportLab, Pillow, Requests, Gunicorn.
- **Frontend:** HTML5, CSS3, Vanilla JavaScript, Jinja2 templates.
- **Cloud & APIs:** AWS (DynamoDB, S3, SNS, IAM, EC2), Google Maps JavaScript API, Google Places API (New), Razorpay API.

---

## 10. Functional & Non-Functional Requirements
### Functional Requirements
- **Authentication:** `+91` OTP registration/login, 5-minute TTL, 60-second resend cooldown, rate limiting, RBAC.
- **Discovery:** Current location / manual city/PIN search with radius filtering and Google Maps directions.
- **Services & Slots:** 13 tailoring categories, tailor-defined INR prices, slot publishing and toggling.
- **Appointments:** Book, accept/reject, cancel, and atomic reschedule with change history.
- **Measurements & Designs:** Inches/cm saved profiles, order measurement snapshots, up to 5 validated images (max 5 MB each).
- **Orders, Payments & Delivery:** Quotations, 10-stage tracker, Razorpay UPI/QR verification, home delivery/shop pickup scheduling, 24-hour SMS reminders, PDF invoice download, verified reviews, Admin moderation.

### Non-Functional Requirements
- **Security:** CSRF tokens on state-changing requests, `HttpOnly`/`SameSite`/`Secure` cookies, no hardcoded secrets, IAM least-privilege policy, Pillow image binary verification.
- **Reliability:** Idempotent Razorpay webhooks and deduplicated SNS notifications.
- **Usability:** Responsive mobile-first layout using Navy Blue, Cream, White, and Gold styling.
- **Localization:** All monetary values in INR (`₹`) and dates/times in `Asia/Kolkata` (IST).

---

## 11. System Architecture Diagram

```mermaid
flowchart LR
    User["Customer / Tailor / Admin Browser"] -->|HTTPS| Nginx["Nginx Reverse Proxy (EC2)"]
    Nginx --> Gunicorn["Gunicorn WSGI + Flask app.py"]
    Gunicorn -->|Boto3| DDB["Amazon DynamoDB (12 Tables)"]
    Gunicorn -->|Boto3 PutObject / Presigned URL| S3["Amazon S3 (Private Bucket)"]
    Gunicorn -->|Boto3 Publish SMS| SNS["Amazon SNS (+91 SMS)"]
    Gunicorn -->|REST API| Places["Google Places API (New)"]
    User -->|Browser SDK| GMaps["Google Maps JS API"]
    User -->|UPI / QR Checkout| RZP["Razorpay Gateway"]
    RZP -->|Webhook & Verify| Gunicorn
    Cron["EC2 Cron (flask process-reminders)"] --> Gunicorn
    EC2Role["AWS IAM Instance Role"] -.->|Least-Privilege Credentials| Gunicorn
```

---

## 12. Data Flow Diagrams (Level 0 & Level 1)

### DFD Level 0 (Context Diagram)
```mermaid
flowchart LR
    C["Customer"] -->|OTP, Search, Booking, Measurements, Design Photos, Payment| SYS["Tailor Booking System (Flask + AWS)"]
    SYS -->|Slots, Tracking, SMS Alerts, PDF Invoice| C
    T["Tailor"] -->|Shop Info, Services, Slots, Quotations, Progress Updates| SYS
    SYS -->|Appointment Requests, Orders, Reviews| T
    A["Admin"] -->|Approvals, Suspensions, Moderation| SYS
    SYS -->|Platform Metrics & Complaints| A
```

### DFD Level 1 (Core Modules)
```mermaid
flowchart TD
    U["User"] --> P1["1.0 OTP Auth & RBAC"]
    P1 -->|Tailor_Users / Tailor_OTP| DB[(DynamoDB)]
    U --> P2["2.0 Maps & Shop Discovery"]
    P2 -->|Tailor_Shops & Google Places| DB
    U --> P3["3.0 Slot & Appointment Engine"]
    P3 -->|Tailor_Slots / Tailor_Appointments| DB
    U --> P4["4.0 Measurements & S3 Design Upload"]
    P4 -->|Tailor_Measurements| DB
    P4 -->|Private Images| S3[(Amazon S3)]
    U --> P5["5.0 Order, Quotation & 10-Stage Tracker"]
    P5 -->|Tailor_Orders| DB
    U --> P6["6.0 Razorpay Checkout & PDF Invoice"]
    P6 -->|Tailor_Payments| DB
    U --> P7["7.0 Delivery & 24h SNS Reminders"]
    P7 -->|Tailor_Deliveries / Tailor_Notifications| DB
    P7 -->|SMS| SNS[Amazon SNS]
```

---

## 13. Use Case Diagram

```mermaid
flowchart LR
    subgraph Actors
        Cust((Customer))
        Tail((Tailor))
        Adm((Admin))
    end
    subgraph Platform Use Cases
        UC1["Register & Login via +91 OTP"]
        UC2["Search Nearby Tailors (Google Maps)"]
        UC3["Book / Reschedule / Cancel Appointment"]
        UC4["Manage Measurements & Upload Design Photos"]
        UC5["Approve Quote, Pay via UPI & Download Invoice"]
        UC6["Schedule Home Delivery / Shop Pickup"]
        UC7["Submit Verified Review"]
        UC8["Register Shop, Services & Slots"]
        UC9["Create Order, Set Quote & Update 10-Stage Progress"]
        UC10["Approve Shops, Moderate Reviews & Resolve Complaints"]
    end
    Cust --> UC1
    Cust --> UC2
    Cust --> UC3
    Cust --> UC4
    Cust --> UC5
    Cust --> UC6
    Cust --> UC7
    Tail --> UC1
    Tail --> UC8
    Tail --> UC3
    Tail --> UC9
    Adm --> UC1
    Adm --> UC10
```

---

## 14. Database Relationship Diagram

```mermaid
erDiagram
    Tailor_Users ||--o{ Tailor_Shops : owns
    Tailor_Users ||--o{ Tailor_Measurements : saves
    Tailor_Users ||--o{ Tailor_Appointments : books
    Tailor_Users ||--o{ Tailor_Orders : places
    Tailor_Shops ||--o{ Tailor_Services : offers
    Tailor_Shops ||--o{ Tailor_Slots : publishes
    Tailor_Shops ||--o{ Tailor_Appointments : receives
    Tailor_Shops ||--o{ Tailor_Orders : fulfills
    Tailor_Slots ||--o| Tailor_Appointments : locks
    Tailor_Orders ||--o{ Tailor_Payments : settles
    Tailor_Orders ||--o| Tailor_Deliveries : schedules
    Tailor_Orders ||--o| Tailor_Reviews : earns
```

---

## 15. DynamoDB Database Design

All 12 tables use **On-Demand (`PAY_PER_REQUEST`)** capacity mode and **String (`S`)** partition keys. Monetary amounts are stored as integer **paise** (`N`) and coordinates/ratings as DynamoDB **Decimal (`N`)** to avoid floating-point rounding errors.

### Table Summary & Schemas

1. **`Tailor_Users`** (PK: `mobile_number` [S])
   - **GSIs:** `role-index` (PK: `role` [S], SK: `created_at` [S]), `user_id-index` (PK: `user_id` [S])
   - **Attributes:** `mobile_number`, `user_id`, `full_name`, `email`, `role` (`customer`|`tailor`|`admin`), `status` (`active`|`suspended`), `city`, `address`, `pincode`, `created_at`, `updated_at`.
   - **Sample JSON:**
     ```json
     {"mobile_number": "+919876543210", "user_id": "USR-261215-A1B2C3D4", "full_name": "Ananya Sharma", "role": "customer", "status": "active", "city": "Bengaluru", "pincode": "560038"}
     ```

2. **`Tailor_Shops`** (PK: `tailor_id` [S])
   - **GSIs:** `owner_mobile-index` (PK: `owner_mobile`), `approval_status-index` (PK: `approval_status`, SK: `created_at`), `city-index` (PK: `city_lower`, SK: `approval_status`)
   - **Attributes:** `tailor_id`, `owner_mobile`, `shop_name`, `owner_name`, `description`, `address`, `area`, `city`, `city_lower`, `state`, `pincode`, `latitude` (N), `longitude` (N), `opening_time`, `closing_time`, `specialties` (L), `delivery_available` (BOOL), `delivery_charge_paise` (N), `delivery_slots` (L), `approval_status`, `avg_rating` (N), `review_count` (N).

3. **`Tailor_Services`** (PK: `service_id` [S])
   - **GSI:** `tailor_id-index` (PK: `tailor_id`, SK: `category`)
   - **Attributes:** `service_id`, `tailor_id`, `category`, `service_name`, `description`, `starting_price_paise` (N), `estimated_days` (N), `is_available` (BOOL), `created_at`.

4. **`Tailor_Slots`** (PK: `slot_id` [S], format `{tailor_id}#{YYYY-MM-DD}#{HH:MM}`)
   - **GSI:** `tailor_date-index` (PK: `tailor_id`, SK: `slot_date`)
   - **Attributes:** `slot_id`, `tailor_id`, `slot_date`, `slot_time`, `capacity` (N), `booked_count` (N), `is_booked` (BOOL), `appointment_id`, `is_active` (BOOL).
   - **Concurrency Control:** Booking uses `ConditionExpression="attribute_exists(slot_id) AND is_active = :true AND is_booked = :false"` to guarantee atomic single-reservation locking.

5. **`Tailor_Appointments`** (PK: `appointment_id` [S])
   - **GSIs:** `customer_mobile-index` (PK: `customer_mobile`, SK: `created_at`), `tailor_id-index` (PK: `tailor_id`, SK: `appointment_date`)
   - **Attributes:** `appointment_id`, `customer_mobile`, `customer_name`, `tailor_id`, `shop_name`, `service_id`, `service_name`, `slot_id`, `appointment_date`, `appointment_time`, `purpose`, `special_instructions`, `status`, `history` (L), `created_at`, `updated_at`.

6. **`Tailor_Measurements`** (PK: `measurement_id` [S])
   - **GSI:** `customer_mobile-index` (PK: `customer_mobile`, SK: `updated_at`)
   - **Attributes:** `measurement_id`, `customer_mobile`, `recorded_by_tailor_id`, `profile_label`, `garment_type`, `unit` (`inches`|`cm`), `chest`, `waist`, `hip`, `shoulder`, `neck`, `sleeve_length`, `shirt_length`, `trouser_length`, `inseam`, `blouse_length`, `armhole`, `additional_measurements`, `special_instructions`.

7. **`Tailor_Orders`** (PK: `order_id` [S])
   - **GSIs:** `customer_mobile-index` (PK: `customer_mobile`, SK: `created_at`), `tailor_id-index` (PK: `tailor_id`, SK: `created_at`)
   - **Attributes:** `order_id`, `customer_mobile`, `customer_name`, `tailor_id`, `shop_name`, `appointment_id`, `service_id`, `service_name`, `quantity`, `measurement_id`, `measurement_snapshot` (M), `design_photo_keys` (L), `estimated_price_paise` (N), `final_price_paise` (N), `delivery_charge_paise` (N), `tax_paise` (N), `total_payable_paise` (N), `quotation_approved` (BOOL), `payment_status`, `order_status`, `status_history` (L), `delivery_mode`, `delivery_id`.

8. **`Tailor_Payments`** (PK: `payment_id` [S])
   - **GSIs:** `order_id-index`, `customer_mobile-index`, `gateway_order_id-index`
   - **Attributes:** `payment_id`, `order_id`, `customer_mobile`, `tailor_id`, `amount_paise` (N), `currency` (`INR`), `gateway` (`razorpay`), `gateway_order_id`, `gateway_payment_id`, `gateway_signature`, `payment_method`, `payment_status`, `invoice_number`, `webhook_processed_events` (L), `refund_id`.

9. **`Tailor_Deliveries`** (PK: `delivery_id` [S])
   - **GSIs:** `order_id-index`, `customer_mobile-index`, `tailor_id-index`, `reminder_status-index` (PK: `reminder_sent`, SK: `scheduled_date`)
   - **Attributes:** `delivery_id`, `order_id`, `customer_mobile`, `tailor_id`, `delivery_mode`, `recipient_name`, `recipient_mobile`, `house_flat_no`, `street`, `landmark`, `area`, `city`, `state`, `pincode`, `scheduled_date`, `scheduled_slot`, `delivery_charge_paise` (N), `delivery_status`, `reminder_sent` (`PENDING`|`SENT`|`FAILED`), `reminder_sent_at`, `history` (L).

10. **`Tailor_Reviews`** (PK: `review_id` [S])
    - **GSIs:** `tailor_id-index`, `order_id-index`
    - **Attributes:** `review_id`, `order_id`, `tailor_id`, `customer_mobile`, `customer_name`, `overall_rating`, `stitching_quality_rating`, `timely_delivery_rating`, `customer_service_rating`, `review_text`, `moderation_status`.

11. **`Tailor_OTP`** (PK: `mobile_number` [S])
    - **TTL Configuration:** Attribute `ttl` (Unix epoch seconds, `now + 300`). DynamoDB automatically expires stale OTP records.
    - **Attributes:** `mobile_number`, `otp_hash`, `otp_salt`, `purpose`, `pending_role`, `pending_name`, `expires_at`, `ttl`, `last_sent_at`, `request_count`, `request_window_start`, `verify_attempts`, `used` (BOOL).

12. **`Tailor_Notifications`** (PK: `notification_id` [S])
    - **GSIs:** `recipient_mobile-index`, `dedup_key-index`
    - **Attributes:** `notification_id`, `dedup_key`, `recipient_mobile`, `event_type`, `message`, `channel`, `status`, `sns_message_id`, `error_detail`, `related_id`, `created_at`.

### Manual AWS Console Creation Steps
1. Open **AWS Console → DynamoDB → Tables → Create table**.
2. Enter the exact **Table name** (e.g., `Tailor_Users`) and **Partition key** (`mobile_number`, type **String**).
3. Under **Table settings**, select **Customize settings → Read/write capacity settings → On-demand**.
4. After creation, open each table → **Indexes** tab → **Create index** to add the GSIs listed above (all String keys, Projection: All).
5. On `Tailor_OTP`, open **Additional settings → Time to Live (TTL) → Turn on**, set attribute name to `ttl`.
*(Tip: Running `flask --app app init-db` creates all 12 tables, GSIs, and TTL automatically.)*

---

## 16. AWS Service Descriptions
- **Amazon DynamoDB:** Fully managed NoSQL key-value/document database storing all 12 application tables with single-digit millisecond reads via GSIs and conditional writes.
- **Amazon SNS:** Dispatches direct transactional SMS messages to `+91` numbers for OTP verification, appointment actions, order milestones, payments, and 24-hour delivery reminders.
- **Amazon S3:** Private encrypted object store for uploaded clothing design photos, served exclusively via authorized presigned URLs.
- **AWS IAM:** Supplies short-lived instance credentials via an EC2 Role governed by `iam_policy.json` without storing static AWS keys on disk.
- **Amazon EC2:** Hosts the Flask application in Mumbai (`ap-south-1`) behind Gunicorn, Nginx, and Let's Encrypt HTTPS.

---

## 17. Module Descriptions
1. **Authentication & RBAC Module (`register`, `login`, `verify_otp_page`, `role_required`):** Handles `+91` normalization, 6-digit OTP HMAC hashing, rate limiting, session security, and role isolation.
2. **Discovery & Maps Module (`search_tailors`, `api_maps_search`):** Combines Haversine distance queries on approved `Tailor_Shops` with Google Places API (New) text searches.
3. **Shop, Services & Slot Module (`tailor_registration`, `manage_services`, `manage_slots`):** Lets tailors configure shop coordinates, 13 service categories, INR rates, and time slots.
4. **Appointment Booking Module (`book_appointment`, `appointment_action`):** Reserves and releases slots atomically on booking, cancellation, and rescheduling.
5. **Measurements & Design Upload Module (`measurements_page`, `upload_design`):** Stores reusable garment dimensions, snapshots them onto orders, and validates image binaries via Pillow before S3 upload.
6. **Orders & Progress Module (`create_order`, `tailor_set_quote`, `customer_approve_quote`, `update_order_status`, `track_order`):** Manages quotations and the 10-stage timeline.
7. **Payments & PDF Invoice Module (`checkout_page`, `api_create_payment_order`, `api_verify_payment`, `api_payment_webhook`, `download_invoice`):** Processes Razorpay UPI/QR payments and generates ReportLab PDF receipts.
8. **Delivery, Reminders & Reviews Module (`delivery_page`, `process_pending_reminders`, `reviews_page`):** Schedules home delivery/pickup, runs cron SMS reminders, and records verified post-completion reviews.
9. **Admin Governance Module (`admin_dashboard`):** Approves/suspends shops and users, moderates reviews, resolves complaints, and monitors platform metrics.

---

## 18. Implementation Procedure & Amazon EC2 Deployment (From Scratch)

1. **Create an AWS Account & Select Region:** Sign up at aws.amazon.com and select **Asia Pacific (Mumbai) `ap-south-1`** from the top-right region selector.
2. **Create DynamoDB Tables:** Run `flask --app app init-db` (with temporary admin CLI credentials on your local setup machine) or create the 12 tables manually in the DynamoDB Console.
3. **Configure Amazon SNS:** Open **Amazon SNS → Text messaging (SMS)**, verify test `+91` numbers in the SMS Sandbox, and submit production + Indian DLT approval when going live.
4. **Create Private S3 Bucket:** Open **S3 → Create bucket** in `ap-south-1`, keep **Block all public access** checked, and enable default SSE-S3 encryption.
5. **Create & Attach IAM Role:**
   - Open **IAM → Policies → Create policy → JSON**, paste `iam_policy.json` (replacing `YOUR_AWS_ACCOUNT_ID` and bucket name).
   - Open **IAM → Roles → Create role → AWS Service → EC2**, attach the policy, and name it `TailorBookingEC2Role`.
6. **Launch EC2 Instance:**
   - Open **EC2 → Launch instance**, choose **Ubuntu Server 24.04 LTS** (`t2.micro` or `t3.small`).
   - Create/download a `.pem` key pair.
   - Under **Advanced details → IAM instance profile**, select `TailorBookingEC2Role`.
7. **Configure Security Group:** Allow inbound **SSH (22)** from *My IP*, **HTTP (80)** from `0.0.0.0/0`, and **HTTPS (443)** from `0.0.0.0/0`. Never open port 5000 publicly in production.
8. **Connect via SSH & Install Packages:**
   ```bash
   chmod 400 tailor-key.pem
   ssh -i tailor-key.pem ubuntu@YOUR_EC2_PUBLIC_IP
   sudo apt update && sudo apt install -y python3 python3-venv python3-pip nginx certbot python3-certbot-nginx
   ```
9. **Upload Project Files & Configure Environment:**
   ```bash
   scp -i tailor-key.pem -r Tailor_Booking ubuntu@YOUR_EC2_PUBLIC_IP:/home/ubuntu/
   cd /home/ubuntu/Tailor_Booking
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env
   nano .env
   ```
   Set `APP_MODE=production`, `DEV_OTP_MODE=false`, `USE_LOCAL_MOCK_DB=false`, `SESSION_COOKIE_SECURE=true`, strong `FLASK_SECRET_KEY`, `AWS_S3_BUCKET`, Google Maps keys, and Razorpay keys.
10. **Run Gunicorn via Systemd:**
    Create `/etc/systemd/system/tailor_booking.service`:
    ```ini
    [Unit]
    Description=Gunicorn service for Tailor Booking
    After=network.target

    [Service]
    User=ubuntu
    Group=www-data
    WorkingDirectory=/home/ubuntu/Tailor_Booking
    EnvironmentFile=/home/ubuntu/Tailor_Booking/.env
    ExecStart=/home/ubuntu/Tailor_Booking/.venv/bin/gunicorn --workers 3 --bind 127.0.0.1:8000 app:app

    [Install]
    WantedBy=multi-user.target
    ```
    Start and enable it:
    ```bash
    sudo systemctl daemon-reload
    sudo systemctl enable --now tailor_booking
    ```
11. **Configure Nginx & HTTPS:**
    Create `/etc/nginx/sites-available/tailor_booking`:
    ```nginx
    server {
        listen 80;
        server_name yourdomain.com www.yourdomain.com;

        client_max_body_size 30M;

        location / {
            proxy_pass http://127.0.0.1:8000;
            proxy_set_header Host $host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;
        }
    }
    ```
    Enable and obtain SSL certificate:
    ```bash
    sudo ln -s /etc/nginx/sites-available/tailor_booking /etc/nginx/sites-enabled/
    sudo nginx -t && sudo systemctl restart nginx
    sudo certbot --nginx -d yourdomain.com -d www.yourdomain.com
    ```
12. **Configure Cron Job for 24-Hour Reminders:**
    ```bash
    crontab -e
    ```
    Add:
    ```cron
    0 * * * * cd /home/ubuntu/Tailor_Booking && /home/ubuntu/Tailor_Booking/.venv/bin/flask --app app process-reminders >> /home/ubuntu/reminders.log 2>&1
    ```
13. **Check Logs, Monitor Costs & Clean Up:**
    - **Logs:** `sudo journalctl -u tailor_booking -f` and `sudo tail -f /var/log/nginx/error.log`.
    - **Costs:** Open **AWS Billing & Cost Management → Budgets**, create a monthly zero-spend / ₹500 alert budget.
    - **Cleanup after demonstration:** Terminate the EC2 instance, empty and delete the S3 bucket, delete all 12 DynamoDB tables, delete the IAM role/policy, and release any Elastic IP.

---

## 19. Testing and Test Cases

An automated `unittest` suite was executed against the Flask test client in Development Mode (`APP_MODE=development`, `USE_LOCAL_MOCK_DB=true`). Note: During the initial execution, 5 test groups passed and 2 failed (`test_05` uncovered an operator mismatch `'='` vs `'EQ'` in `LocalDynamoTable._match_boto_condition` inside `app.py`, and `test_06` needed a logout step between customer/tailor test logins). Both fixes were applied to `app.py` and the test helper; re-execution of the updated suite was not permitted in the workspace tool session and should be run locally by the developer via `python -m unittest`.

| Test Case ID | Scenario | Expected Result | Observed Execution Status |
| :--- | :--- | :--- | :--- |
| TC-01 | Valid & invalid `+91` mobile registration, duplicate prevention | Rejects invalid numbers & duplicate accounts; rejects `role=admin` self-registration | **Passed** (executed) |
| TC-02 | Successful & unsuccessful OTP verification | Wrong OTP decrements attempts; valid OTP logs in & creates user | **Passed** (executed) |
| TC-03 | Expired OTP rejection | OTP older than 5 minutes is rejected | **Passed** (executed) |
| TC-04 | Unauthorised Admin / Tailor access | Customer requesting `/admin/dashboard` or `/tailor/dashboard` receives HTTP 403 | **Passed** (executed) |
| TC-05 | Google Maps search & location permission denied fallback | Search returns distance-sorted registered shops; manual city query works without lat/lng; never fabricates Google Places | **Passed** (executed) |
| TC-06 | Responsive mobile interface & AWS SNS error resilience | Viewport & `#navToggle` present; simulated `ClientError` on SNS logs safely and records `FAILED` | **Passed** (executed) |
| TC-07 | Appointment booking, double booking prevention, reschedule, cancel | Conditional write blocks duplicate slot; reschedule frees old slot; cancel releases slot | **Failed initially** (due to `LocalDynamoTable` operator `'='` bug); **Fixed in `app.py`, pending local re-run** |
| TC-08 | Measurements, design photo upload (valid PNG & spoofed `.jpg`), quotation, Razorpay test payment, webhook idempotency, delivery & 24h reminders, PDF invoice, cross-customer 403, verified reviews | End-to-end flow validates binary images, blocks unpaid/other-customer invoice access, generates `%PDF-`, prevents duplicate webhooks/reminders/reviews | **Failed at login helper** before reaching end of flow; **Fixed helper, pending local re-run** |

---

## 20. Output Screenshots
Run the application locally (`python app.py`) and capture screenshots of the following screens for your college project report:
1. Homepage (`http://127.0.0.1:5000/`) showing hero banner *"Perfect Fit, Just a Click Away."*
2. OTP Registration & Verification screen showing Dev OTP banner.
3. Google Maps Tailor Discovery (`http://127.0.0.1:5000/search-tailors`) separating Registered vs Google Maps shops.
4. Customer, Tailor, and Admin Dashboards.
5. 10-Stage Order Progress Tracker (`tracking.html`) and downloaded ReportLab PDF Invoice.

---

## 21. Security Features
- **CSRF Protection:** Per-session HMAC-compared CSRF token on all state-changing routes.
- **Role-Based Access Control:** Strict route decorators and per-record ownership validation on orders, invoices, measurements, deliveries, and S3 photos.
- **No Plaintext OTPs:** Stored solely as salted HMAC-SHA256 digests with 5-minute TTL, 60-second cooldown, and 5-attempt lock.
- **Backend Image Verification:** Pillow binary verification prevents disguised script/executable uploads; private S3 bucket blocks public access.
- **Payment Integrity:** Server-calculated INR paise totals, Razorpay HMAC signature verification, and webhook event deduplication.

---

## 22. Limitations
- Live SMS delivery in India requires AWS SNS production approval and DLT entity/template registration.
- Google Places API (New) and Maps JavaScript API require a billing-enabled Google Cloud project.
- Live UPI payments require Razorpay KYC merchant verification; Test Mode is used for demonstration.

---

## 23. Future Enhancements
- AI body measurement estimation from customer camera photos.
- Multi-language regional UI support (Hindi, Tamil, Telugu, Kannada, Marathi, Bengali).
- Automated tailor payout settlements via Razorpay Route.
- WhatsApp Business API notifications alongside Amazon SNS SMS.

---

## 24. Conclusion
Tailor Booking successfully demonstrates a production-inspired, beginner-accessible cloud web application using Python Flask and AWS. It solves real operational challenges in Indian tailoring—appointment clashes, measurement tracking, transparent pricing, secure UPI payments, and timely deliveries—while adhering to AWS security and DynamoDB modeling best practices.

---

## 25. References
1. Flask Documentation — https://flask.palletsprojects.com/
2. Boto3 AWS SDK for Python — https://boto3.amazonaws.com/v1/documentation/api/latest/index.html
3. Amazon DynamoDB Developer Guide — https://docs.aws.amazon.com/dynamodb/
4. Amazon SNS SMS Documentation — https://docs.aws.amazon.com/sns/latest/dg/sns-mobile-phone-number-as-subscriber.html
5. Google Maps Platform Places API (New) — https://developers.google.com/maps/documentation/places/web-service/text-search
6. Razorpay Payment Gateway Docs — https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/
7. ReportLab User Guide — https://docs.reportlab.com/

---

## 26. Project Viva Questions & Answers

1. **Q: Why did you choose Amazon DynamoDB instead of MySQL/RDS?**
   **A:** DynamoDB is serverless, requires zero database patching, supports on-demand pay-per-request pricing suited for college/startup projects, offers built-in TTL for automatic OTP expiry, and enforces atomic conditional writes to prevent double bookings.
2. **Q: How do you prevent two customers from booking the exact same appointment slot simultaneously?**
   **A:** `Tailor_Slots` uses a DynamoDB conditional `UpdateItem` requiring `attribute_exists(slot_id) AND is_active = :true AND is_booked = :false`. Only the first concurrent request succeeds; the second receives `ConditionalCheckFailedException`.
3. **Q: Why are uploaded clothing design photos not stored in a Flask `static/` folder?**
   **A:** Any file in `static/` is publicly downloadable by anyone guessing the URL, and EC2 local disk files are lost if an instance is replaced. Storing images in a private Amazon S3 bucket and serving temporary presigned URLs ensures privacy and durability.
4. **Q: How is the OTP secured inside DynamoDB?**
   **A:** We never store plaintext OTPs. The backend hashes the 6-digit OTP with a per-record random salt and the server's secret key using HMAC-SHA256, sets a 5-minute TTL, limits verification to 5 attempts, and marks the OTP as used once verified.
5. **Q: Why do we need two separate Google Maps API keys?**
   **A:** The Browser key is exposed in HTML/JS for rendering the map and is restricted by HTTP referrer. The Server key calls Google Places API (New) from Flask and is restricted by the EC2 server's IP address so external users cannot abuse it.
6. **Q: How does Razorpay verify that a customer did not tamper with the payment amount or fake a success response?**
   **A:** The order amount is computed strictly on the Flask backend from the confirmed order total, and after checkout, Flask verifies the `razorpay_signature` using HMAC-SHA256 with `RAZORPAY_KEY_SECRET` and checks the payment status/amount via Razorpay's API.
7. **Q: Why do you store a `measurement_snapshot` inside `Tailor_Orders`?**
   **A:** Customers may update their saved measurement profile months later for new outfits. Snapshotting the measurements at order creation ensures active or historical orders always keep the exact dimensions used for stitching.
8. **Q: What is the role of Gunicorn and Nginx on EC2?**
   **A:** Flask's built-in server is single-threaded and meant only for development. Gunicorn runs multiple Python worker processes reliably, and Nginx acts as a reverse proxy handling HTTPS (SSL termination), buffering, and static/header security.
