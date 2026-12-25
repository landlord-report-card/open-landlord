"""Keep database errors out of the public logs of scheduled jobs."""
import logging

from sqlalchemy.exc import SQLAlchemyError


def run(main):
	"""Run a job's main() and return its exit code. A database error is logged by its kind only.

	The full text can name the server, the user, or a row, and GitHub Actions logs on this public
	repository can be read by anyone. Run the script on your own computer to see the whole error.
	"""
	try:
		return main()
	except SQLAlchemyError as err:
		# A driver error is wrapped more than once when a script catches and raises it again.
		code = getattr(getattr(err, "orig", None), "pgcode", None)
		logging.error("Stopped by a database error: %s%s. Details are left out of public logs.",
		              type(err).__name__, " (code %s)" % code if code else "")
		return 1
