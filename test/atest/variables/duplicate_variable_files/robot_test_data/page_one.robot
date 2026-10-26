*** Settings ***
Variables       ./page_one.yaml


*** Variables ***
${other label}      Other


*** Test Cases ***
Test Page One
    Log    ${other label}
