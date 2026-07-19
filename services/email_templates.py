from config import Config


def rejection_email(applicant_name: str) -> tuple[str, str]:
    name = applicant_name or "there"
    subject = f"Your application for {Config.JOB_TITLE}"
    body = f"""Hi {name},

Thank you for applying for the {Config.JOB_TITLE} role and for taking the time to share your background with us.

After careful review, we've decided not to move forward with your application at this time. This isn't a reflection of your abilities — we simply had a limited number of openings and a highly competitive applicant pool.

We'll keep your resume on file and would encourage you to apply again for future openings that match your experience.

Wishing you the best in your search.

Best regards,
{Config.RECRUITER_NAME}
"""
    return subject, body


def acceptance_email(applicant_name: str) -> tuple[str, str]:
    name = applicant_name or "there"
    subject = f"Good news about your application for {Config.JOB_TITLE}"
    body = f"""Hi {name},

Great news — after reviewing your application for the {Config.JOB_TITLE} role, we'd like to move forward with you to the next stage of our process.

Our team will be in touch shortly with next steps and scheduling details.

Congratulations, and thank you for your patience!

Best regards,
{Config.RECRUITER_NAME}
"""
    return subject, body
