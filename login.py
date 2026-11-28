import openeo
con = openeo.connect("openeo.dataspace.copernicus.eu")
con.authenticate_oidc_device(max_poll_time=600, store_refresh_token=True)
info = con.describe_account()
print("LOGGED_IN as", info.get("user_id"))
