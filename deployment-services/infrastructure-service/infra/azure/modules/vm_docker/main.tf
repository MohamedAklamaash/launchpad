data "azurerm_resource_group" "scope" {
  name = var.scope
}

# Azure requires an admin key on Linux VMs. Nothing ever uses it: port 22 is closed, password
# login is off, and operators sign in with Entra ID (AADSSHLoginForLinux) or use Run Command.
resource "tls_private_key" "unused_admin" {
  algorithm = "ED25519"
}

resource "azurerm_network_security_group" "host" {
  name                = "${var.name}-host"
  location            = var.region
  resource_group_name = data.azurerm_resource_group.scope.name
  tags                = var.labels

  security_rule {
    name                       = "web"
    priority                   = 100
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_ranges    = ["80", "443"]
    source_address_prefix      = "Internet"
    destination_address_prefix = "*"
  }
}

resource "azurerm_public_ip" "host" {
  name                = "${var.name}-host"
  location            = var.region
  resource_group_name = data.azurerm_resource_group.scope.name
  allocation_method   = "Static"
  sku                 = "Standard"
  domain_name_label   = "${var.name}-host"
  tags                = var.labels
}

resource "azurerm_network_interface" "host" {
  name                = "${var.name}-host"
  location            = var.region
  resource_group_name = data.azurerm_resource_group.scope.name
  tags                = var.labels

  ip_configuration {
    name                          = "primary"
    subnet_id                     = var.subnet_id
    private_ip_address_allocation = "Dynamic"
    public_ip_address_id          = azurerm_public_ip.host.id
  }
}

resource "azurerm_network_interface_security_group_association" "host" {
  network_interface_id      = azurerm_network_interface.host.id
  network_security_group_id = azurerm_network_security_group.host.id
}

resource "azurerm_linux_virtual_machine" "host" {
  name                            = "${var.name}-host"
  location                        = var.region
  resource_group_name             = data.azurerm_resource_group.scope.name
  size                            = var.instance_size
  admin_username                  = "launchpad"
  disable_password_authentication = true
  network_interface_ids           = [azurerm_network_interface.host.id]
  custom_data                     = base64encode(templatefile("${path.module}/cloud-init.yaml.tftpl", { proxy_image = var.proxy_image }))
  encryption_at_host_enabled      = false
  tags                            = var.labels

  admin_ssh_key {
    username   = "launchpad"
    public_key = tls_private_key.unused_admin.public_key_openssh
  }

  identity {
    type         = "SystemAssigned, UserAssigned"
    identity_ids = [var.workload_identity]
  }

  os_disk {
    caching              = "ReadWrite"
    storage_account_type = "StandardSSD_LRS"
    disk_size_gb         = 30
  }

  source_image_reference {
    publisher = "Canonical"
    offer     = "ubuntu-24_04-lts"
    sku       = "server"
    version   = "latest"
  }
}

resource "azurerm_virtual_machine_extension" "entra_login" {
  name                       = "AADSSHLoginForLinux"
  virtual_machine_id         = azurerm_linux_virtual_machine.host.id
  publisher                  = "Microsoft.Azure.ActiveDirectory"
  type                       = "AADSSHLoginForLinux"
  type_handler_version       = "1.0"
  auto_upgrade_minor_version = true
  tags                       = var.labels
}
