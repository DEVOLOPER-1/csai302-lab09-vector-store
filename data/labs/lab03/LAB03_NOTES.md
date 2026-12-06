Architecture

Python scripts --> PostgreSQL node1 on port 5434 (TLS verify-full)
Python scripts --> RustFS on port 9000 (S3 API, HTTP)

PostgreSQL only keeps the metadata row: file name, size, sha256, bucket, object_key.
The actual file bytes go to RustFS under the key students/<student_id>/<uuid>-<filename>.

Volumes:
- postgres volume holds the database files
- rustfs volume holds the object data


Upload trace (upload.py 1 CSAI302_Lab03_Practice.pdf)

1. path.read_bytes() reads the whole file into data.
2. hashlib computes sha256 from data, this will be used later to check integrity.
3. mimetypes guesses content_type from the file name extension.
4. key is built with a uuid prefix so it never collides with existing objects.
5. s3.put_object() sends data to RustFS - this is the S3 write operation.
6. connect_db() opens TLS connection to postgres.
7. INSERT ... RETURNING id stores the metadata and returns the new document id.
8. if the INSERT raises anything, the except block calls s3.delete_object() to remove the uploaded object so nothing is left orphaned.


Failure case (student_id = 99 does not exist)

put_object() works fine, bytes are in RustFS.
The INSERT then fails with a foreign key violation since student 99 is not in lab03.students.
The except block runs delete_object() to clean up the S3 object.
A case cleanup does not handle: if delete_object() also fails (e.g. RustFS is down at that moment) the object stays in S3 with no database row pointing to it.


Download trace (download.py <document_id>)

1. connect_db() connects to postgres over TLS.
2. SELECT fetches file_name, bucket, object_key, sha256 for the given id.
3. if row is None the script exits with an error message.
4. s3_client().get_object() fetches the bytes from RustFS using bucket and key from the row.
5. sha256 of what we got is compared to what was stored at upload time.
6. if they match, data is written to downloads/<file_name>.


Test output

$ python labs/lab03/large_objects/upload.py 1 labs/lab03/CSAI302_Lab03_Practice.pdf
document 2: 63,234 bytes stored at s3://lab03/students/1/51ecff554c364f3b927e82613e0bef37-CSAI302_Lab03_Practice.pdf

$ python labs/lab03/large_objects/verify.py 2
VALID

$ python labs/lab03/large_objects/verify.py 999
NO_RECORD


Short answers

What does sslmode=verify-full check that sslmode=require does not?
require just makes sure the connection is encrypted. verify-full also checks the server certificate against the CA certificate so you know the server is actually who it says it is. with require only someone could sit between you and postgres with a fake certificate and you would not notice.

Why does upload.py delete an S3 object after a failed SQL insert? Why is this not an atomic transaction across both systems?
the file is already in S3 before the INSERT runs. if INSERT fails there is no row pointing to it so it becomes an orphan taking up space. delete_object cleans it up.
it cannot be atomic because S3 and postgres are two separate systems with no shared transaction. there is no way to rollback both at once, so one can succeed while the other fails.
