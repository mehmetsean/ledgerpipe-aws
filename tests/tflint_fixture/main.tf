resource "aws_instance" "probe" {
  ami           = "ami-12345678"
  instance_type = "t99.nope"
}
