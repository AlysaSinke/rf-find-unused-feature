*** Settings ***
Variables       ./locators_two.yaml


*** Keywords ***
Use Widget
    Log    ${widget label}
