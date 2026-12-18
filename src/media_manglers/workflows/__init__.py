"""Whole workflows run in Python, one per module (cross-platform plan, A1).

Each was a PowerShell function in ``Video Mangler.ps1``. Its Python version takes a versioned job, calls the same
``media_manglers`` helpers the PowerShell version calls (in this process instead of one process per helper), and
returns a result of the same shape. The PowerShell version stays the one Windows uses until the Python version
matches it.
"""
