Date         | Finished      |  What broke   | What I learned  |

25/11/2026   |Created silodrop-dev user, setup budget, set region to mumbai, and creted repo    |  the cost already gave the alert because for clg work i already used some   |   about the IAM, billing and how to select a region by the factors   |

25/11/2026  | Created a S3 bucket and added files in it | ntg broked | I learnt about S3, how it works and the object URL, the predigned URL and the prefixes |

25/11/26   | Created a lambda function | Deployed a lambda_handler.py in code and tested| The init duration--cold start for setup | Learnt the code and test, the logs--cloudWatch, the permission poliies(what is allowed to do), the trust policies(who is allowed to do) , sts-Security service token----provide the temporary role  |

26/11/2026   | Created the IAM-inline policy and the lambda function for presigned URL | I copied the slash (the escape character of json) nd  it failed | I learnt abt the inline policies, the handlers, the boto3--(aws python library), and experimented how the link works by removing the inline policies, by changing the role's resource and tried uploading after the expiry time

26/11/2026   | Created the sqs service, the s3 event notifier and the processor handler, a new role for sqs | ntg broke | When uploaded to S3 the s3 event notifier successfully sent the notification to sqs, and the processor works and send it to the sqs and sqs to lambda

26/11/20226   | Created a dynamoDB and the inline poilicy  for it and the processor lambda_handler(updated version) | When i detached inline policy i thought the upload itself will not happen , but i was wrong the upload happend because of the pre-signed url and ntg to do with inline ddb policy, we cloud watch that only in cloudWatch  | I learnt the dynamoDB, its features and the inline policy for this  

27/11/2026    | Created the ECR, and dockerfile and the lambda using the container image | went through many breaks such as docker port i gave wrong....was not in the right dir (small mistakes) and the media type error ---becouse of the logs while building (Rebuilt with --provenance=false and pushed again) | I learnt abt the docker file, image, container, the ECR 

27/11/2026  | Downloaded the ClamAV 1.4 and wrote the new app.py and the Dockerfile | The dnf minimalistic cmds alone broke(like search, which all these keywords did not exist)  | I learnt the temporary docker build command and visually noticed the ClamAV test results for normal file and EICAR file 

29/11/2026   | Real pipeline built with scanner and aws | Policy never attached (SQS trigger failed), function stuck at 128 MB/3 s (killed), `status` vs `scan_status` mismatch (silent), ECR push timed out (retry fixed it), plus two typos (`test-evenf.json`, PowerShell `$?`), and your deliberate 512 MB and zero-byte break tests. | I learnt to create role, attach poliies...understood the workflow of the pipeline...what to crete to do next...i can visualize and do the next steps easily |

29/11/2026   | Now built the security force of the SiloDrop, which is tenant based roles and the removed the s3:PutObject full beckets pocily to presign and only set to tenant only uploads | ntg broke | I leant the security importance for each tenant, and here came the session based policy, where every tenant will have the same execution role (like a template), but the session policy will allows only the particular tenant upload only |

29/11/2026   | DLQ , created a DQL and connected it with source queue with maxReceiveCount=3  | I actually thought the cloudWatch woukd have the test, but it was not there (visibility timeout), then it was in the messages in flight | I learnt why we use DLQ ans and it explains the fail-closed our scanner raises an error on anything except exit codes 0 or 1. That means "could not scan" now ends up in the DLQ. The rule stays the same: an unscanned file never gets a CLEAN record. The DLQ just makes those files visible.

29/11/2026   | I created a quarantune bucket and a audit log dynamodb and updated the scanner policy | Policies attached wrong | I learnt how to segregate the clean and infected files and the audit logs which is the primary log that cant be overwritten by anybody, and the EICAR file went to quarantine too

30/11/2026   |  I creted tge SNS topic , and three alarms - DLQ Alarm, Scanner Error Alarm, and the Infected file Alarm  | ntg broke | I learnt the CloudWatch metrics and the alarm creation and testes all three alarms and email received to all three tests

30/11/2026   | I created the test_scanner.py file | the tmp folder in scanner was the problem, the windows did not accept it, so in the test_scanner changed env for this | I learnt about the pytest, moto and the Continous integration withe tests passed, also tried to break it purposly and it workdes too

1/12/2026    | I created the terraform file, with variables, versions, outputs, storage and the .tfvars and .tfstate | Mismatched variable name | I learnt how the terraform file works and how i did that without interuptimg the works i done manually